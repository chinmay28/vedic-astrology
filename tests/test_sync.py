"""Sync tests: the verdict table, the merge, the carrying, the HTTP API.

Layered like the feature. vv.py is pure and is tested as a table.
syncstore.py is tested store-to-store with no network: `exchange()`
below is exactly what peersync does, minus the wire. peersync.py and
the /api/sync routes are tested with two real servers on ephemeral
ports - including one of them being switched off and coming back.
"""
import json
import pathlib
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from kundali.webapp import peersync, syncstore
from kundali.webapp import vv as V
from kundali.webapp.server import build_server
from kundali.webapp.store import SCHEMA, Store, validate, validate_place

C3 = {"name": "C3", "birth_date": "1993-11-26", "birth_time": "22:03",
      "tz": "Asia/Kolkata", "lat": 14.6197, "lon": 74.8354,
      "place": "Sirsi", "ayanamsa": "raman", "varsha_years": "2026"}
C2 = {"name": "C2", "birth_date": "2026-05-12", "birth_time": "15:26",
      "tz": "America/Los_Angeles", "lat": 37.3382, "lon": -121.8863,
      "place": "San Jose", "ayanamsa": "raman"}
C1 = {"name": "C1", "birth_date": "1961-03-04", "birth_time": "06:10",
      "tz": "Europe/London", "lat": 51.5072, "lon": -0.1276,
      "place": "London", "ayanamsa": "lahiri"}
P1 = {"name": "Sirsi, Karnataka, India", "lat": 14.6197, "lon": 74.8354,
      "tz": "Asia/Kolkata", "notes": "birthplace"}

STATIC = (pathlib.Path(__file__).resolve().parents[1]
          / "kundali" / "webapp" / "static")


# ============================================================ vv: pure

@pytest.mark.parametrize("a, b, order", [
    ({}, {}, V.EQUAL),
    ({"a": 1}, {"a": 1}, V.EQUAL),
    ({"a": 2}, {"a": 1}, V.NEWER),
    ({"a": 1, "b": 1}, {"a": 1}, V.NEWER),
    ({"a": 1}, {}, V.NEWER),
    ({"a": 1}, {"a": 2}, V.OLDER),
    ({}, {"b": 1}, V.OLDER),
    ({"a": 1}, {"b": 1}, V.CONCURRENT),
    ({"a": 2, "b": 1}, {"a": 1, "b": 2}, V.CONCURRENT),
])
def test_compare(a, b, order):
    assert V.compare(a, b) == order


def test_merge_and_bump_leave_their_arguments_alone():
    a, b = {"a": 2, "b": 1}, {"b": 3, "c": 1}
    assert V.merge(a, b) == {"a": 2, "b": 3, "c": 1}
    assert V.bump(a, "a") == {"a": 3, "b": 1}
    assert V.bump(a, "z") == {"a": 2, "b": 1, "z": 1}
    assert (a, b) == ({"a": 2, "b": 1}, {"b": 3, "c": 1})
    # A merge has seen both, so it is never older than either.
    assert V.compare(V.merge(a, b), a) == V.NEWER
    assert V.compare(V.merge(a, b), b) == V.NEWER


@pytest.mark.parametrize("raw", [
    "", "not json", "[1]", None, 7, '{"a": "x"}', '{"a": -1}', '{"a": 1.5}',
    '{"a": true}', {"": 1},
])
def test_decode_reads_damage_as_the_empty_version(raw):
    assert V.decode(raw) == {}


def test_encode_round_trips():
    assert V.decode(V.encode({"b": 2, "a": 1})) == {"a": 1, "b": 2}
    assert V.decode({"a": 1, "junk": "x"}) == {"a": 1}


A1, B1, AB = {"a": 1}, {"b": 1}, {"a": 1, "b": 1}


@pytest.mark.parametrize("mine, mine_live, theirs, theirs_live, same, verdict", [
    # theirs has seen everything mine has, and more: take it, whatever
    # either of them is.
    (A1, True, AB, True, False, V.TAKE_THEIRS),
    (A1, True, AB, False, False, V.TAKE_THEIRS),        # deleted there
    (A1, False, AB, True, False, V.TAKE_THEIRS),        # revived there
    (A1, False, AB, False, True, V.TAKE_THEIRS),
    # theirs is what mine already has, or less: nothing to do.
    (A1, True, A1, True, True, V.KEEP_MINE),
    (AB, True, A1, True, False, V.KEEP_MINE),
    (AB, False, A1, True, False, V.KEEP_MINE),          # a stale copy
    (AB, True, A1, False, False, V.KEEP_MINE),          # a stale deletion
    # each changed it without seeing the other's change...
    (A1, True, B1, True, True, V.JOIN_BOTH),            # ...to the same thing
    (A1, False, B1, False, False, V.JOIN_BOTH),         # ...both deleted it
    (A1, False, B1, False, True, V.JOIN_BOTH),
    (A1, True, B1, True, False, V.CONFLICT),            # ...differently
    (A1, True, B1, False, False, V.CONFLICT),           # changed vs deleted
    (A1, False, B1, True, False, V.CONFLICT),           # deleted vs changed
    # `same` is not looked at unless both are live.
    (A1, True, B1, False, True, V.CONFLICT),
    (A1, False, B1, True, True, V.CONFLICT),
])
def test_decide(mine, mine_live, theirs, theirs_live, same, verdict):
    assert V.decide(mine, mine_live, theirs, theirs_live, same) == verdict


# ======================================================== store: counting

@pytest.fixture()
def pair(tmp_path):
    return (Store(str(tmp_path / "a.sqlite")),
            Store(str(tmp_path / "b.sqlite")))


def versions(store, plural="charts"):
    """name -> version vector, as the store would share it."""
    return {r["name"]: r["vv"]
            for r in syncstore.export_state(store)[plural]}


def test_every_write_path_is_counted(pair):
    a, _ = pair
    me = syncstore.instance(a)
    rec = a.create(validate(C3))
    assert versions(a) == {"C3": {me: 1}}

    a.update(rec["id"], validate({**C3, "notes": "edited"}))
    assert versions(a) == {"C3": {me: 2}}

    # Saving a form nobody touched is not a change...
    a.update(rec["id"], validate({**C3, "notes": "edited"}))
    assert versions(a) == {"C3": {me: 2}}
    # ...and neither is restoring a backup of what is already there.
    a.import_json(a.export_json())
    assert versions(a) == {"C3": {me: 2}}

    uid = syncstore.export_state(a)["charts"][0]["uid"]
    a.delete(rec["id"])
    state = syncstore.export_state(a)
    assert state["charts"] == []
    assert state["tombstones"] == [
        {"kind": "chart", "key": uid, "label": "C3", "vv": {me: 3}}]


def test_places_are_counted_the_same_way(pair):
    a, _ = pair
    me = syncstore.instance(a)
    rec = a.create_place(validate_place(P1))
    a.update_place(rec["id"], validate_place({**P1, "notes": "x"}))
    assert versions(a, "places") == {P1["name"]: {me: 2}}
    a.delete_place(rec["id"])
    assert [t["kind"] for t in syncstore.export_state(a)["tombstones"]] \
        == ["place"]


def test_sync_bookkeeping_stays_out_of_the_api_and_the_backups(pair):
    a, _ = pair
    rec = a.create(validate(C3))
    place = a.create_place(validate_place(P1))
    for row in (rec, a.get(rec["id"]), a.list()[0], place, a.places()[0],
                a.export_json()["charts"][0]):
        assert "uid" not in row and "vv" not in row
    assert "uid" not in a.export_csv() and "vv" not in a.export_csv()


def test_an_old_database_is_upgraded_in_place(tmp_path):
    """A database written before sync existed: the installers back it up
    and then start the new code on it."""
    path = str(tmp_path / "old.sqlite")
    old = sqlite3.connect(path)
    old.executescript(SCHEMA)               # the schema as it shipped
    stamp = "2026-01-01T00:00:00Z"
    for rec in (validate(C3), validate(C2)):
        old.execute(
            "INSERT INTO charts (name, birth_date, birth_time, tz, lat, lon,"
            " place, ayanamsa, varsha_years, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [*rec.values(), stamp, stamp])
    old.execute("INSERT INTO places (name, lat, lon, tz, notes, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [*validate_place(P1).values(), stamp, stamp])
    old.commit()
    assert "uid" not in {r[1] for r in old.execute(
        "PRAGMA table_info(charts)")}
    old.close()

    store = Store(path)
    me = syncstore.instance(store)
    state = syncstore.export_state(store)
    # Nothing lost or rewritten...
    assert [(c["id"], c["name"], c["created_at"]) for c in store.list()] \
        == [(2, "C2", stamp), (1, "C3", stamp)]
    assert store.places()[0]["tz"] == "Asia/Kolkata"
    # ...and every row is now this instance's, at its first version.
    uids = [r["uid"] for r in state["charts"] + state["places"]]
    assert len(set(uids)) == 3 and all(len(u) == 32 for u in uids)
    assert all(r["vv"] == {me: 1} for r in state["charts"] + state["places"])

    # Opening it again changes nothing: same name, same uids.
    again = Store(path)
    assert syncstore.instance(again) == me
    assert syncstore.export_state(again) == state

    # And it syncs like any other.
    fresh = Store(str(tmp_path / "fresh.sqlite"))
    exchange(store, fresh)
    assert [c["name"] for c in fresh.list()] == ["C2", "C3"]


# ===================================================== syncstore: merging

def exchange(caller, callee):
    """What peersync does, without the wire: the callee folds in the
    caller's state and answers with its own, which the caller folds in.
    Returns (what changed on the callee, what changed on the caller)."""
    took = syncstore.apply_state(callee, syncstore.export_state(caller))
    gave = syncstore.apply_state(caller, syncstore.export_state(callee))
    return took, gave


def content(store):
    """What the store holds, without what is each database's own."""
    drop = ("id", "created_at", "updated_at")
    strip = lambda rows: sorted(                              # noqa: E731
        (tuple((k, v) for k, v in r.items() if k not in drop) for r in rows))
    return strip(store.list()), strip(store.places())


def assert_converged(a, b):
    assert content(a) == content(b)
    sa, sb = syncstore.export_state(a), syncstore.export_state(b)
    for key in ("charts", "places", "tombstones"):
        assert sa[key] == sb[key], key
    assert syncstore.conflicts(a) == syncstore.conflicts(b) == []


NOTHING = {"added": 0, "updated": 0, "removed": 0, "conflicts": 0,
           "skipped": 0}


def test_what_one_has_the_other_gets(pair):
    a, b = pair
    a.create(validate(C3))
    a.create_place(validate_place(P1))
    b.create(validate(C2))
    took, gave = exchange(a, b)
    assert took == {**NOTHING, "added": 2}
    assert gave == {**NOTHING, "added": 1}
    assert [c["name"] for c in a.list()] == ["C2", "C3"]
    assert_converged(a, b)
    # A record arrives as the row it was saved as - timestamps included.
    assert a.list()[0]["created_at"] == b.list()[0]["created_at"]


def test_applying_twice_changes_nothing(pair):
    a, b = pair
    a.create(validate(C3))
    exchange(a, b)
    before = syncstore.export_state(b)
    assert exchange(a, b) == (NOTHING, NOTHING)
    assert exchange(b, a) == (NOTHING, NOTHING)
    assert syncstore.export_state(b) == before


def test_a_change_reaches_the_other_in_either_direction(pair):
    a, b = pair
    rec = a.create(validate(C3))
    exchange(a, b)
    a.update(rec["id"], validate({**C3, "birth_time": "22:05"}))
    assert exchange(a, b)[0] == {**NOTHING, "updated": 1}
    assert b.list()[0]["birth_time"] == "22:05"

    b.update(b.list()[0]["id"], validate({**C3, "ayanamsa": "lahiri"}))
    assert exchange(a, b)[1] == {**NOTHING, "updated": 1}
    assert a.list()[0]["ayanamsa"] == "lahiri"
    assert_converged(a, b)


def test_an_old_state_arriving_late_is_ignored(pair):
    a, b = pair
    rec = a.create(validate(C3))
    stale = syncstore.export_state(a)
    a.update(rec["id"], validate({**C3, "notes": "newer"}))
    exchange(a, b)
    assert syncstore.apply_state(b, stale) == NOTHING
    assert b.list()[0]["notes"] == "newer"


def test_a_deletion_reaches_the_other(pair):
    a, b = pair
    rec = a.create(validate(C3))
    a.create(validate(C2))
    exchange(a, b)
    a.delete(rec["id"])
    assert exchange(a, b)[0] == {**NOTHING, "removed": 1}
    assert [c["name"] for c in b.list()] == ["C2"]
    assert_converged(a, b)
    # ...and a copy of the record from before it went does not revive it.
    assert exchange(b, a) == (NOTHING, NOTHING)


def test_a_tombstone_for_something_never_seen_is_kept_and_passed_on(
        pair, tmp_path):
    a, b = pair
    rec = a.create(validate(C3))
    c = Store(str(tmp_path / "c.sqlite"))
    stale = syncstore.export_state(a)       # C3, live, as c will hear of it
    a.delete(rec["id"])
    exchange(a, b)                          # b never saw C3 alive
    assert len(syncstore.export_state(b)["tombstones"]) == 1
    syncstore.apply_state(c, stale)
    assert len(c.list()) == 1
    syncstore.apply_state(c, syncstore.export_state(b))
    assert c.list() == []


def test_changes_to_different_records_never_conflict(pair):
    a, b = pair
    a.create(validate(C3))
    a.create(validate(C2))
    a.create_place(validate_place(P1))
    exchange(a, b)
    ids = {c["name"]: c["id"] for c in a.list()}
    a.update(ids["C3"], validate({**C3, "notes": "on a"}))
    a.create(validate(C1))
    b.update({c["name"]: c["id"] for c in b.list()}["C2"],
             validate({**C2, "notes": "on b"}))
    b.delete_place(b.places()[0]["id"])
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 0
    assert {c["name"]: c["notes"] for c in a.list()} \
        == {"C1": "", "C2": "on b", "C3": "on a"}
    assert a.places() == []
    assert_converged(a, b)


def test_the_same_change_made_on_both_is_not_a_conflict(pair):
    a, b = pair
    a.create(validate(C3))
    exchange(a, b)
    for s in (a, b):
        s.update(s.list()[0]["id"], validate({**C3, "notes": "agreed"}))
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 0
    assert_converged(a, b)
    # Both having deleted it is the same change too.
    for s in (a, b):
        s.delete(s.list()[0]["id"])
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 0
    assert_converged(a, b)


@pytest.fixture()
def conflicted(pair):
    """C3 changed on both while apart; C2 untouched."""
    a, b = pair
    a.create(validate(C3))
    a.create(validate(C2))
    exchange(a, b)
    for s, note in ((a, "from a"), (b, "from b")):
        rec = next(c for c in s.list() if c["name"] == "C3")
        s.update(rec["id"], validate({**C3, "notes": note,
                                      "birth_time": "22:03" if s is a
                                      else "22:30"}))
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 1
    return a, b


def test_a_conflict_is_parked_with_both_copies_kept(conflicted):
    a, b = conflicted
    note = lambda s: next(c for c in s.list()                 # noqa: E731
                          if c["name"] == "C3")["notes"]
    assert (note(a), note(b)) == ("from a", "from b")         # untouched

    (ca,), (cb,) = syncstore.conflicts(a), syncstore.conflicts(b)
    assert (ca["kind"], ca["label"]) == ("chart", "C3")
    assert ca["key"] == cb["key"]
    # Each sees the same two copies, from its own side...
    assert ca["mine"] == cb["theirs"] and ca["theirs"] == cb["mine"]
    # ...in a person's terms.
    assert ca["mine"]["Notes"] == "from a"
    assert ca["theirs"]["Birth time"] == "22:30"
    assert list(ca["mine"]) == [
        "Name", "Birth date", "Birth time", "Timezone", "Latitude",
        "Longitude", "Place", "Ayanamsa", "Varshaphala years", "Notes"]

    # Syncing again does not settle it, lose it, or list it twice.
    exchange(a, b)
    exchange(b, a)
    assert len(syncstore.conflicts(a)) == len(syncstore.conflicts(b)) == 1
    assert (note(a), note(b)) == ("from a", "from b")


@pytest.mark.parametrize("keep_theirs, winner", [(False, "from a"),
                                                 (True, "from b")])
def test_resolving_on_one_side_settles_both(conflicted, keep_theirs, winner):
    a, b = conflicted
    (c,) = syncstore.conflicts(a)
    syncstore.resolve(a, c["kind"], c["key"], keep_theirs)
    assert syncstore.conflicts(a) == []
    took, gave = exchange(a, b)             # the choice is just a newer copy
    assert took["conflicts"] == gave["conflicts"] == 0
    assert {r["notes"] for s in (a, b) for r in s.list()
            if r["name"] == "C3"} == {winner}
    assert_converged(a, b)
    with pytest.raises(LookupError):
        syncstore.resolve(a, c["kind"], c["key"], keep_theirs)


def test_two_people_settling_it_differently_are_asked_again(conflicted):
    """One on each instance, each keeping their own, before the two are
    next in touch. That must not leave two different records that both
    claim to be the latest."""
    a, b = conflicted
    for s in (a, b):
        (c,) = syncstore.conflicts(s)
        syncstore.resolve(s, c["kind"], c["key"], False)
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 1
    (c,) = syncstore.conflicts(b)
    syncstore.resolve(b, c["kind"], c["key"], True)
    exchange(a, b)
    assert_converged(a, b)
    assert next(r for r in a.list() if r["name"] == "C3")["notes"] == "from a"


def test_two_people_settling_it_the_same_way_are_not(conflicted):
    a, b = conflicted
    (c,) = syncstore.conflicts(a)
    syncstore.resolve(a, c["kind"], c["key"], False)    # a keeps a's
    syncstore.resolve(b, c["kind"], c["key"], True)     # b keeps a's too
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 0
    assert_converged(a, b)


@pytest.fixture()
def changed_and_deleted(pair):
    """A place edited on a and deleted on b while apart."""
    a, b = pair
    rec = a.create_place(validate_place(P1))
    exchange(a, b)
    a.update_place(rec["id"], validate_place({**P1, "notes": "kept"}))
    b.delete_place(b.places()[0]["id"])
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 1
    return a, b


def test_a_change_against_a_deletion_is_a_conflict(changed_and_deleted):
    a, b = changed_and_deleted
    assert len(a.places()) == 1 and b.places() == []    # neither was forced
    (ca,), (cb,) = syncstore.conflicts(a), syncstore.conflicts(b)
    assert ca["kind"] == "place" and ca["label"] == P1["name"]
    assert ca["mine"]["Notes"] == "kept" and ca["theirs"] is None
    assert cb["mine"] is None and cb["theirs"]["Notes"] == "kept"


@pytest.mark.parametrize("side, keep_theirs, survives", [
    ("a", False, True),      # the editor keeps the edit
    ("a", True, False),      # the editor accepts the deletion
    ("b", False, False),     # the deleter keeps it deleted
    ("b", True, True),       # the deleter takes the edit back
])
def test_resolving_a_change_against_a_deletion(changed_and_deleted, side,
                                               keep_theirs, survives):
    a, b = changed_and_deleted
    s = a if side == "a" else b
    (c,) = syncstore.conflicts(s)
    syncstore.resolve(s, c["kind"], c["key"], keep_theirs)
    exchange(a, b)
    exchange(b, a)
    assert [p["notes"] for p in a.places()] == (["kept"] if survives else [])
    assert_converged(a, b)


def test_the_same_record_made_separately_on_each_becomes_one(pair):
    """The same person entered on both, or one backup restored on both:
    two uids for what is one chart."""
    a, b = pair
    backup = {"charts": [C3, C2], "places": [P1]}
    a.import_json(backup)
    b.import_json(backup)
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 0
    assert len(a.list()) == len(b.list()) == 2
    assert len(a.places()) == len(b.places()) == 1
    assert_converged(a, b)
    # And from then on it is one record: an edit travels.
    a.update(a.list()[0]["id"], validate({**C2, "notes": "one record"}))
    exchange(b, a)
    assert b.list()[0]["notes"] == "one record"
    assert_converged(a, b)


def test_made_separately_but_differently_is_asked_about(pair):
    a, b = pair
    a.create(validate({**C3, "ayanamsa": "raman"}))
    b.create(validate({**C3, "ayanamsa": "lahiri"}))
    took, gave = exchange(a, b)
    assert took["conflicts"] == gave["conflicts"] == 1
    assert len(a.list()) == len(b.list()) == 1          # one chart, not two
    (c,) = syncstore.conflicts(b)
    assert (c["mine"]["Ayanamsa"], c["theirs"]["Ayanamsa"]) \
        == ("lahiri", "raman")
    syncstore.resolve(b, c["kind"], c["key"], True)
    exchange(a, b)
    assert_converged(a, b)
    assert a.list()[0]["ayanamsa"] == "raman"


def test_duplicates_on_one_side_pair_up_the_same_way_from_both(pair):
    a, b = pair
    a.create(validate(C3))
    a.create(validate(C3))              # the same chart saved twice on a
    b.create(validate(C3))
    exchange(a, b)
    exchange(b, a)
    assert len(a.list()) == len(b.list()) == 2          # not three
    assert_converged(a, b)


def test_what_does_not_pass_validation_is_left_out_not_fatal(pair):
    a, b = pair
    a.create(validate(C3))
    state = syncstore.export_state(a)
    good = state["charts"][0]
    state["charts"] = [
        {**good, "uid": "1" * 32, "tz": "Mars/Olympus"},
        {**good, "uid": "2" * 32, "lat": 123},
        {**good, "uid": "../../etc"},
        "not a record", good]
    state["tombstones"] = [{"kind": "host", "key": "x"}, 7]
    assert syncstore.apply_state(b, state) \
        == {**NOTHING, "added": 1, "skipped": 4}
    assert [c["name"] for c in b.list()] == ["C3"]


def test_a_stored_timezone_arrives_as_stored(pair, monkeypatch):
    """Sync moves records; it looks nothing up and computes nothing."""
    from kundali.webapp import geocode, service
    boom = lambda *a, **k: pytest.fail("sync reached past the store")  # noqa
    monkeypatch.setattr(geocode, "timezone_at", boom)
    monkeypatch.setattr(geocode, "search", boom)
    monkeypatch.setattr(service, "summary", boom)
    a, b = pair
    a.create(validate({**C3, "tz": "Asia/Colombo"}))    # deliberately odd
    a.create_place(validate_place({**P1, "tz": ""}))    # deliberately none
    exchange(a, b)
    assert b.list()[0]["tz"] == "Asia/Colombo"
    assert b.places()[0]["tz"] == ""


def test_a_state_from_this_very_database_is_refused(pair):
    a, _ = pair
    a.create(validate(C3))
    with pytest.raises(syncstore.SelfError):
        syncstore.apply_state(a, syncstore.export_state(a))
    for junk in (None, [], {}, {"instance": ""}, {"instance": 5}):
        with pytest.raises(ValueError):
            syncstore.apply_state(a, junk)


def test_a_merge_is_all_or_nothing(pair, monkeypatch):
    a, b = pair
    a.create(validate(C3))
    a.create(validate(C2))
    a.create_place(validate_place(P1))
    before = syncstore.export_state(b)
    real, calls = syncstore._Merger.put, []

    def fail_on_third(self, *args):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("the disk filled up")
        return real(self, *args)

    monkeypatch.setattr(syncstore._Merger, "put", fail_on_third)
    with pytest.raises(RuntimeError):
        syncstore.apply_state(b, syncstore.export_state(a))
    assert b.list() == [] and b.places() == []
    assert syncstore.export_state(b) == before
    # ...and the store is not left thinking a sync is still being
    # applied, which would stop it counting its own changes.
    monkeypatch.undo()
    rec = b.create(validate(C1))
    b.update(rec["id"], validate({**C1, "notes": "counted"}))
    assert versions(b) == {"C1": {syncstore.instance(b): 2}}
    exchange(a, b)
    assert_converged(a, b)


def test_the_merge_works_on_the_in_memory_store_too(tmp_path):
    a, b = Store(":memory:"), Store(str(tmp_path / "b.sqlite"))
    a.create(validate(C3))
    exchange(a, b)
    exchange(b, a)
    assert_converged(a, b)
    assert a.list()[0]["name"] == "C3"      # and it still reads as before


# ====================================================== peersync: carrying

@pytest.mark.parametrize("typed, url", [
    ("raspberrypi.local", "http://raspberrypi.local:8777"),
    ("  192.168.1.5  ", "http://192.168.1.5:8777"),
    ("192.168.1.5:9090", "http://192.168.1.5:9090"),
    ("http://pi.local/", "http://pi.local:8777"),
    ("http://pi.local:8777/#/data", "http://pi.local:8777"),
    ("https://kundali.example.org", "https://kundali.example.org"),
    ("https://kundali.example.org:8443/x", "https://kundali.example.org:8443"),
    ("[fe80::1]", "http://[fe80::1]:8777"),
    ("user:secret@pi.local", "http://pi.local:8777"),
    ("PI.Local", "http://pi.local:8777"),
])
def test_normalize_url(typed, url):
    assert peersync.normalize_url(typed) == url


@pytest.mark.parametrize("typed", ["", "   ", "ftp://pi.local", "http://",
                                   "pi.local:port", "two words"])
def test_normalize_url_refuses_what_it_cannot_call(typed):
    with pytest.raises(ValueError):
        peersync.normalize_url(typed)


def call(base, path, method="GET", body=None):
    """-> (status, parsed JSON)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as res:
            return res.status, json.loads(res.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def wait_for(check, what, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    pytest.fail(f"timed out waiting for {what}")


class Instance:
    """One Janma Kundali on an ephemeral port, that can be switched off
    and brought back on the same port with the same database."""

    def __init__(self, db, name, port=0):
        self.db, self.name = str(db), name
        self.port = port
        self.start()

    def start(self):
        self.httpd = build_server("127.0.0.1", self.port, self.db,
                                  quiet=True, sync_interval=0.2,
                                  name=self.name)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def get(self, path):
        return call(self.base, path)[1]

    def post(self, path, body=None, method="POST"):
        return call(self.base, path, method, body or {})

    def charts(self):
        return {c["name"]: c for c in self.get("/api/charts")["charts"]}

    def conflicts(self):
        return self.get("/api/sync")["conflicts"]


@pytest.fixture()
def two(tmp_path):
    a = Instance(tmp_path / "a.sqlite", "pi")
    b = Instance(tmp_path / "b.sqlite", "laptop")
    yield a, b
    for inst in (a, b):
        try:
            inst.stop()
        except Exception:                               # noqa: BLE001
            pass


def test_two_instances_stay_the_same_through_one_being_off(two):
    a, b = two

    # ---- a fresh instance says so, and is not syncing with anyone
    st = a.get("/api/sync")
    assert (st["peer"], st["last_sync_at"], st["conflicts"]) == ("", None, [])
    assert a.post("/api/sync/run")[0] == 409

    # ---- pair: a is given b's address; b needs nothing set
    a.post("/api/charts", C3)
    b.post("/api/places", P1)
    status, st = a.post("/api/sync/pair", {"address": f"127.0.0.1:{b.port}"})
    assert status == 200, st
    assert st["peer"] == b.base and st["peer_name"] == "laptop"
    assert st["last_sync_at"] and st["last_error"] == ""
    # The first exchange happened inside the pairing, both ways.
    assert list(b.charts()) == ["C3"]
    assert [p["name"] for p in a.get("/api/places")["places"]] == [P1["name"]]
    # b shows who has been calling it, and calls nobody itself.
    st = b.get("/api/sync")
    assert (st["peer"], st["peer_name"], st["called"]) == ("", "pi", True)
    assert a.get("/api/sync")["called"] is False

    # ---- a change on a appears on b by itself (the write kicks the loop)
    a.post("/api/charts", C2)
    wait_for(lambda: "C2" in b.charts(), "C2 to reach b")
    # ---- and a change on b is picked up at a's next call
    b.post(f"/api/charts/{b.charts()['C2']['id']}", {**C2, "notes": "b"},
           "PUT")
    wait_for(lambda: a.charts()["C2"]["notes"] == "b", "b's edit to reach a")

    # ---- b is switched off; a carries on by itself
    b.stop()
    a.post(f"/api/charts/{a.charts()['C3']['id']}",
           {**C3, "notes": "edited on the pi"}, "PUT")
    a.post("/api/charts", C1)
    wait_for(lambda: a.get("/api/sync")["last_error"], "a to notice b is off")
    st = a.get("/api/sync")
    assert "could not reach" in st["last_error"]
    assert st["peer"] == b.base                         # still paired
    assert a.post("/api/sync/run")[0] == 502            # a status, not a crash
    assert set(a.charts()) == {"C1", "C2", "C3"}        # and still serving

    # ---- meanwhile b's database changes too: the same chart, differently,
    # and a different one. (Its server is off, so this goes straight to
    # the file - which the triggers count like any other write.)
    off = Store(b.db)
    ids = {c["name"]: c["id"] for c in off.list()}
    off.update(ids["C3"], validate({**C3, "notes": "edited on the laptop"}))
    off.update(ids["C2"], validate({**C2, "notes": "only the laptop"}))
    off.delete_place(off.places()[0]["id"])

    # ---- b comes back, same address, and they catch up by themselves
    b.start()
    wait_for(lambda: a.conflicts() and b.conflicts(),
             "the conflict to be listed on both")
    wait_for(lambda: "C1" in b.charts(), "a's new chart to reach b")
    wait_for(lambda: a.charts()["C2"]["notes"] == "only the laptop",
             "b's other edit to reach a")
    wait_for(lambda: a.get("/api/places")["places"] == [],
             "b's deletion to reach a")
    assert a.get("/api/sync")["last_error"] == ""

    # The one record both changed is on both lists, and neither copy was
    # overwritten.
    (ca,), (cb,) = a.conflicts(), b.conflicts()
    assert ca["label"] == cb["label"] == "C3" and ca["key"] == cb["key"]
    assert ca["mine"]["Notes"] == cb["theirs"]["Notes"] == "edited on the pi"
    assert ca["theirs"]["Notes"] == cb["mine"]["Notes"] \
        == "edited on the laptop"
    assert a.charts()["C3"]["notes"] == "edited on the pi"
    assert b.charts()["C3"]["notes"] == "edited on the laptop"

    # ---- settle it on one - the called side, which has no address to
    # call - and both end up the same
    assert b.post("/api/sync/resolve", {"kind": "chart", "key": cb["key"],
                                        "keep": "sideways"})[0] == 400
    status, st = b.post("/api/sync/resolve",
                        {"kind": cb["kind"], "key": cb["key"],
                         "keep": "mine"})
    assert status == 200 and st["conflicts"] == []
    wait_for(lambda: a.charts()["C3"]["notes"] == "edited on the laptop",
             "b's choice to reach a")
    wait_for(lambda: a.conflicts() == [], "a's list to clear")
    assert b.post("/api/sync/resolve", {"kind": "chart", "key": cb["key"],
                                        "keep": "mine"})[0] == 404

    strip = lambda inst: {                                    # noqa: E731
        n: {k: v for k, v in c.items() if k != "id"}
        for n, c in inst.charts().items()}
    wait_for(lambda: strip(a) == strip(b), "the two to hold the same charts")
    assert set(strip(a)) == {"C1", "C2", "C3"}
    assert_converged(Store(a.db), Store(b.db))

    # ---- stop syncing: both keep what they hold, changes stay put
    status, st = a.post("/api/sync/unpair")
    assert status == 200
    assert (st["peer"], st["peer_name"], st["last_sync_at"]) == ("", "", None)
    a.post("/api/charts", {**C1, "name": "After"})
    time.sleep(0.8)
    assert "After" not in b.charts() and len(b.charts()) == 3


def test_a_wrong_address_is_heard_about_at_once_and_not_kept(two):
    a, b = two
    b.stop()                                    # nothing is listening there
    status, body = a.post("/api/sync/pair",
                          {"address": f"127.0.0.1:{b.port}"})
    assert status == 502 and "could not reach" in body["error"]
    assert a.get("/api/sync")["peer"] == ""
    assert a.post("/api/sync/pair", {"address": ""})[0] == 400
    assert a.post("/api/sync/pair", {"address": "ftp://x"})[0] == 400


def test_an_instance_cannot_be_paired_with_itself_or_its_copy(two, tmp_path):
    a, b = two
    status, body = a.post("/api/sync/pair",
                          {"address": f"127.0.0.1:{a.port}"})
    assert status == 502 and "itself" in body["error"]
    assert a.get("/api/sync")["peer"] == ""

    # A copy of the database file goes by the same name in every version
    # vector, so the two could never tell their changes apart.
    a.post("/api/charts", C3)
    copy = tmp_path / "copy.sqlite"
    copy.write_bytes(Store(a.db).raw_bytes())
    clone = Instance(copy, "clone")
    try:
        status, body = a.post("/api/sync/pair",
                              {"address": f"127.0.0.1:{clone.port}"})
        assert status == 502 and "copy of its database" in body["error"]
    finally:
        clone.stop()


def test_the_exchange_refuses_what_is_not_this_format(two):
    a, _ = two
    for body in ({}, {"format": 99, "state": {"instance": "x"}},
                 {"format": peersync.FORMAT},
                 {"format": peersync.FORMAT, "state": {"instance": ""}}):
        status, out = a.post("/api/sync/exchange", body)
        assert status == 409 and "different versions" in out["error"], body
    # A well-formed empty state from a stranger is an exchange like any.
    status, out = a.post("/api/sync/exchange", {
        "format": peersync.FORMAT, "name": "stranger",
        "state": {"instance": "feedfacefeedface"}})
    assert status == 200
    assert out["format"] == peersync.FORMAT and out["name"] == "pi"
    assert set(out["state"]) == {"instance", "charts", "places",
                                 "tombstones"}


def test_a_body_nobody_reads_does_not_poison_the_connection(two):
    """Browsers keep the connection alive, and "stop syncing" and "sync
    now" take no input - what is posted to them must still be consumed."""
    import http.client
    a, _ = two
    conn = http.client.HTTPConnection("127.0.0.1", a.port, timeout=10)
    try:
        for path, method, want in (("/api/sync/unpair", "POST", 200),
                                   ("/api/sync/run", "POST", 409),
                                   ("/api/sync", "GET", 200),
                                   ("/api/charts/999", "DELETE", 404),
                                   ("/api/sync", "GET", 200)):
            conn.request(method, path, body=b'{"ignored": true}',
                         headers={"Content-Type": "application/json"})
            res = conn.getresponse()
            res.read()
            assert res.status == want, (method, path)
    finally:
        conn.close()


def test_a_server_from_before_syncing_is_named_as_such(two):
    """What an older kundali-web answers a route it does not have."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Old(BaseHTTPRequestHandler):
        def do_POST(self):
            body = b'{"error": "no such endpoint"}'
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    old = HTTPServer(("127.0.0.1", 0), Old)
    threading.Thread(target=old.serve_forever, daemon=True).start()
    try:
        a, _ = two
        status, body = a.post(
            "/api/sync/pair",
            {"address": f"127.0.0.1:{old.server_address[1]}"})
        assert status == 502 and "too old to sync" in body["error"]
        assert a.get("/api/sync")["peer"] == ""
    finally:
        old.shutdown()
        old.server_close()


def test_something_that_is_not_a_janma_kundali_is_named_as_such(two):
    a, b = two
    # The static shell answers 200 with HTML, as any web server might.
    sync = a.httpd.sync
    with pytest.raises(peersync.Unreachable) as err:
        sync._post(b.base + "/index.html?", {})
    assert "did not answer like a Janma Kundali" in str(err.value)


def test_the_loop_survives_anything_and_reports_it(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "s.sqlite"))
    store.set_setting(peersync.SETTING_PEER, "http://127.0.0.1:1")
    said = []
    sync = peersync.PeerSync(store, name="x", interval=0.05, log=said.append)
    boom = {"n": 0}

    def explode(url):
        boom["n"] += 1
        raise RuntimeError("something nobody thought of")

    monkeypatch.setattr(sync, "_exchange", explode)
    sync.start()
    try:
        wait_for(lambda: boom["n"] >= 3, "the loop to keep going")
        assert "RuntimeError" in sync.status()["last_error"]
        assert len(said) == 1, "said once, not every interval"
    finally:
        sync.stop()
    wait_for(lambda: not sync._thread.is_alive(), "the loop to end")


def test_no_lock_is_held_across_the_network(tmp_path, monkeypatch):
    """While the exchange is on the wire the database must be writable
    and service._LOCK free: a slow peer may not stall the app."""
    from kundali.webapp import service
    store = Store(str(tmp_path / "s.sqlite"))
    sync = peersync.PeerSync(store, name="x")
    seen = {}

    def slow_peer(url, envelope):
        seen["lock_free"] = service._LOCK.acquire(blocking=False)
        if seen["lock_free"]:
            service._LOCK.release()
        other = Store(store.path)           # another connection entirely
        seen["wrote"] = other.create(validate(C3))["id"]
        return {"format": peersync.FORMAT, "name": "peer",
                "state": {"instance": "feedfacefeedface"}}

    monkeypatch.setattr(sync, "_post", slow_peer)
    sync._exchange("http://peer.invalid:8777")
    assert seen == {"lock_free": True, "wrote": 1}


def test_sigterm_still_exits_cleanly_while_paired_with_a_dead_peer(tmp_path):
    """The sync loop is a daemon thread: it must never hold up the drain
    that upgrades depend on."""
    db = tmp_path / "paired.sqlite"
    Store(str(db)).set_setting(peersync.SETTING_PEER, "http://127.0.0.1:1")
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, "-m", "kundali.webapp", "--host", "127.0.0.1",
         "--port", str(port), "--db", str(db)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        def up():
            try:
                return call(base, "/api/sync")[1]["last_error"] != ""
            except OSError:
                return False
        wait_for(up, "the server to start and miss its peer", 20)
        assert call(base, "/api/charts", "POST", C3)[0] == 201
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=20) == 0
        out = proc.stdout.read()
        assert "stopped cleanly" in out
        assert "sync: with the Janma Kundali at http://127.0.0.1:1" in out
    finally:
        if proc.poll() is None:
            proc.kill()


# ============================================================ the GUI half

def test_the_shell_offers_sync_and_asks_about_conflicts():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "Sync with another Janma Kundali" in js
    assert "Which one is right?" in js
    for route in ("/api/sync'", "/api/sync/pair", "/api/sync/unpair",
                  "/api/sync/run", "/api/sync/resolve"):
        assert route in js, route
    # The notice is on both lists, and the card under Data & backup.
    assert js.count("watchSync(waiting, renderSyncNotice)") == 2
    assert js.count("watchSync(waiting, renderSync)") == 1
    # Nothing about it is app-only: it is the same in a browser, the PWA
    # and the Android web view.
    body = js[js.index("/* ---------------------------------------------------------------- sync */"):
              js.index("/* ---------------------------------------------------------------- data */")]
    assert "kundaliApp" not in body and "inApp" not in body


def test_the_sync_status_is_never_served_from_the_offline_cache():
    sw = (STATIC / "sw.js").read_text(encoding="utf-8")
    never = sw[sw.index("const NEVER_CACHE"):].split("\n")[0]
    assert "|sync)" in never


def test_nothing_in_the_shell_is_position_fixed():
    """The app-shell rule: in an installed iOS PWA a fixed box is one
    status bar short of the screen."""
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    assert ".notice" in rules
    assert not re.search(r"position\s*:\s*(fixed|sticky)", rules)


def test_peersync_and_geocode_are_the_only_outbound_callers():
    """The project makes two kinds of outbound call and says so. A third
    belongs in one of these two modules or in the docs."""
    pkg = pathlib.Path(peersync.__file__).resolve().parents[1]
    callers = sorted(
        p.relative_to(pkg).as_posix() for p in pkg.rglob("*.py")
        if "urllib.request" in p.read_text(encoding="utf-8")
        or "http.client" in p.read_text(encoding="utf-8")
        or "import socket" in p.read_text(encoding="utf-8"))
    assert callers == ["webapp/geocode.py", "webapp/peersync.py",
                       "webapp/server.py"]
    # server.py's socket use is `_lan_hint`: a UDP socket that is
    # connected to learn the LAN address and never sent on.
    server = (pkg / "webapp" / "server.py").read_text(encoding="utf-8")
    assert "urllib.request" not in server and "urlopen" not in server
