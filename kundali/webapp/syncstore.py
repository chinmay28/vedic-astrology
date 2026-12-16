"""syncstore.py - what one Janma Kundali shares with another, and folding
the other's in.

Nothing here talks to a network. This module turns the database into a
state to hand to the other instance (`export_state`) and folds the other
instance's state into the database (`apply_state`); peersync.py carries
the one to the other. Which copy wins is vv.decide()'s to say, not this
module's.

Contract:
    * What is shared is the saved charts and the saved places - the
      records a person entered. Nothing is computed, here or because of
      a sync: a chart arrives as the same row of fields it was saved as,
      timezone included, and no lookup is made on its account.
    * A record carries a version vector. Whichever copy has seen
      everything the other has is the newer one and replaces it; that is
      how a change made while the other instance was down arrives when
      it is back.
    * A deletion is a record too (a tombstone), so "removed over there"
      can be told from "never heard of it".
    * Where each side made a change the other has not seen, and the
      results differ, nothing is overwritten: both keep their own copy
      and the pair is listed by `conflicts()` until `resolve()` says
      which to keep. The choice counts as newer than both, so it reaches
      the other side as an ordinary update.
    * Applying the same state twice, or an old one, changes nothing, so
      an exchange that fails half way is simply repeated.
    * `apply_state` and `resolve` are one transaction each: all of it is
      written or none of it.
    * What arrives goes through the same `validate()` a form does. A
      record that does not pass is left out (and counted as `skipped`)
      rather than failing the rest.

A chart holds its birthplace as its own coordinates and label - it does
not point at a row in `places` - so the two kinds merge independently
and neither can leave the other dangling.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Callable

from . import vv as V
from .store import (FIELDS, PLACE_FIELDS, Store, _identity, _now,
                    _place_identity, validate, validate_place)

_UID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_STAMP = re.compile(r"^[0-9TZ:. +-]{1,40}$")


class SelfError(ValueError):
    """The state came from this very database - or from a copy of it,
    which goes by the same name in every version vector and so cannot be
    told apart from it."""


@dataclass(frozen=True)
class Kind:
    """What the merge needs to know about one kind of record."""
    name: str                          # in tombstones and conflicts
    plural: str                        # its key in a state
    table: str
    fields: tuple
    validate: Callable[[dict], dict]
    # What makes two records made separately "the same one" - the rule
    # a restore from backup already matches by.
    identity: Callable[[dict], tuple]
    # The record as a person would read it, in the order to show it.
    shown: Callable[[dict], dict]


def _chart_shown(r: dict) -> dict:
    return {"Name": r["name"], "Birth date": r["birth_date"],
            "Birth time": r["birth_time"], "Timezone": r["tz"],
            "Latitude": str(r["lat"]), "Longitude": str(r["lon"]),
            "Place": r["place"], "Ayanamsa": r["ayanamsa"],
            "Varshaphala years": r["varsha_years"], "Notes": r["notes"]}


def _place_shown(r: dict) -> dict:
    return {"Name": r["name"], "Latitude": str(r["lat"]),
            "Longitude": str(r["lon"]), "Timezone": r["tz"],
            "Notes": r["notes"]}


CHART = Kind("chart", "charts", "charts", FIELDS, validate, _identity,
             _chart_shown)
PLACE = Kind("place", "places", "places", PLACE_FIELDS, validate_place,
             _place_identity, _place_shown)
KINDS = (CHART, PLACE)
_BY_NAME = {k.name: k for k in KINDS}


def _result() -> dict:
    return {"added": 0, "updated": 0, "removed": 0, "conflicts": 0,
            "skipped": 0}


def changed(result: dict) -> bool:
    """Whether applying wrote anything a screen would show."""
    return result["added"] + result["updated"] + result["removed"] > 0


# ------------------------------------------------------------ public API

def instance(store: Store) -> str:
    """The name this database goes by in version vectors."""
    with store._conn() as c:
        return c.execute("SELECT instance FROM sync_local").fetchone()[0]


def export_state(store: Store) -> dict:
    """Everything this instance shares, in a stable order."""
    with store._tx(write=False) as c:
        m = _Merger(c)
        return {
            "instance": m.instance,
            **{k.plural: [_wire(k, m.local[k.name][uid])
                          for uid in sorted(m.local[k.name])]
               for k in KINDS},
            "tombstones": [
                {"kind": kind, "key": key, "label": t["label"],
                 "vv": t["vv"]}
                for (kind, key), t in sorted(m.tombs.items())],
        }


def apply_state(store: Store, remote: dict) -> dict:
    """Fold another instance's state into this one; see the contract at
    the top of this file. Returns what it changed here:
    `{added, updated, removed, conflicts, skipped}`."""
    if not isinstance(remote, dict) \
            or not isinstance(remote.get("instance"), str) \
            or not remote["instance"]:
        raise ValueError("that is not a Janma Kundali sync state")
    with store._tx() as c:
        m = _Merger(c)
        if remote["instance"] == m.instance:
            raise SelfError("that state came from this database")
        m.begin()
        # The conflicts are whatever this state disagrees about; the
        # last list was about the last state.
        c.execute("DELETE FROM sync_conflicts")
        tombs = _usable_tombs(remote.get("tombstones"))
        for kind in KINDS:
            theirs = m.usable(kind, remote.get(kind.plural))
            their_tombs = {key: t for (name, key), t in tombs.items()
                           if name == kind.name}
            theirs = m.reconcile(kind, theirs, set(their_tombs))
            m.merge(kind, theirs, their_tombs)
        m.end()
        return m.result


def conflicts(store: Store) -> list[dict]:
    """What the last sync found changed on both sides, as
    `{kind, key, label, mine, theirs}`. `mine` and `theirs` are the two
    copies as `{field label: value}` to show side by side; None means
    that side deleted the record."""
    with store._tx(write=False) as c:
        m = _Merger(c)
        out = []
        for row in c.execute("SELECT kind, key, label, theirs "
                             "FROM sync_conflicts "
                             "ORDER BY kind, label COLLATE NOCASE, key"):
            kind = _BY_NAME.get(row["kind"])
            if kind is None:
                continue
            mine = m.local[kind.name].get(row["key"])
            theirs = _decode_theirs(row["theirs"])
            out.append({"kind": kind.name, "key": row["key"],
                        "label": row["label"],
                        "mine": kind.shown(mine) if mine else None,
                        "theirs": kind.shown(theirs) if theirs else None})
        return out


def resolve(store: Store, kind: str, key: str, keep_theirs: bool) -> dict:
    """Settle a conflict by keeping one side's copy. The result counts
    as newer than both, so the other instance takes it at the next sync
    without asking again. LookupError where there is no such conflict."""
    with store._tx() as c:
        m = _Merger(c)
        k = _BY_NAME.get(kind)
        row = c.execute("SELECT label, theirs, their_vv FROM sync_conflicts "
                        "WHERE kind=? AND key=?", (kind, key)).fetchone()
        if k is None or row is None:
            raise LookupError("that conflict is already settled")
        m.begin()
        m.resolve(k, key, row["label"], _decode_theirs(row["theirs"]),
                  V.decode(row["their_vv"]), keep_theirs)
        c.execute("DELETE FROM sync_conflicts WHERE kind=? AND key=?",
                  (kind, key))
        m.end()
        return m.result


# -------------------------------------------------------------- insides

def _wire(kind: Kind, rec: dict) -> dict:
    """A local record as it crosses: no `id`, which is each database's
    own."""
    return {"uid": rec["uid"], "vv": rec["vv"],
            **{f: rec[f] for f in kind.fields},
            "created_at": rec["created_at"], "updated_at": rec["updated_at"]}


def _decode_theirs(raw: str) -> dict | None:
    if not raw:
        return None
    try:
        rec = json.loads(raw)
    except ValueError:
        return None
    return rec if isinstance(rec, dict) else None


def _stamp(raw, fallback: str) -> str:
    return raw if isinstance(raw, str) and _STAMP.match(raw) else fallback


def _usable_tombs(raw) -> dict:
    out = {}
    for t in raw if isinstance(raw, list) else []:
        if not isinstance(t, dict) or t.get("kind") not in _BY_NAME \
                or not isinstance(t.get("key"), str) \
                or not _UID.match(t["key"]):
            continue
        out[(t["kind"], t["key"])] = {
            "label": str(t.get("label") or "")[:120],
            "vv": V.decode(t.get("vv"))}
    return out


def _same(kind: Kind, a: dict, b: dict) -> bool:
    return all(a[f] == b[f] for f in kind.fields)


class _Merger:
    """Everything this instance shares, as one transaction sees it, and
    the writes a merge makes."""

    def __init__(self, c: sqlite3.Connection) -> None:
        self.c = c
        self.instance = c.execute(
            "SELECT instance FROM sync_local").fetchone()[0]
        self.result = _result()
        self.local: dict[str, dict[str, dict]] = {}
        for kind in KINDS:
            rows = c.execute(f"SELECT * FROM {kind.table}").fetchall()
            self.local[kind.name] = {
                r["uid"]: {**dict(r), "vv": V.decode(r["vv"])} for r in rows}
        self.tombs = {
            (r["kind"], r["key"]): {"label": r["label"],
                                    "vv": V.decode(r["vv"])}
            for r in c.execute("SELECT kind, key, label, vv "
                               "FROM sync_tombstones")}

    # begin and end bracket the writes of a sync, which are another
    # instance's changes and must not be counted as this one's. The flag
    # never leaves the transaction, so no other writer sees it set.
    def begin(self) -> None:
        self.c.execute("UPDATE sync_local SET applying = 1")

    def end(self) -> None:
        self.c.execute("UPDATE sync_local SET applying = 0")

    # ---- reading what arrived
    def usable(self, kind: Kind, raw) -> dict[str, dict]:
        """The other side's records of one kind, by uid, each as clean as
        a form would have made it."""
        out = {}
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict) \
                    or not isinstance(item.get("uid"), str) \
                    or not _UID.match(item["uid"]):
                self.result["skipped"] += 1
                continue
            try:
                rec = kind.validate(item)
            except ValueError:
                self.result["skipped"] += 1
                continue
            now = _now()
            rec.update(uid=item["uid"], vv=V.decode(item.get("vv")),
                       created_at=_stamp(item.get("created_at"), now),
                       updated_at=_stamp(item.get("updated_at"), now))
            out[rec["uid"]] = rec
        return out

    # ---- writing
    def put(self, kind: Kind, local: dict | None, rec: dict,
            version: dict) -> None:
        """Write `rec`'s content at `version`: over `local`, or as a new
        row where there is none."""
        vals = [rec[f] for f in kind.fields]
        if local is None:
            cols = ", ".join(("uid", "vv", *kind.fields, "created_at",
                              "updated_at"))
            marks = ", ".join("?" * (len(kind.fields) + 4))
            self.c.execute(
                f"INSERT INTO {kind.table} ({cols}) VALUES ({marks})",
                [rec["uid"], V.encode(version), *vals, rec["created_at"],
                 rec["updated_at"]])
            return
        sets = ", ".join(f"{f}=?" for f in kind.fields)
        self.c.execute(
            f"UPDATE {kind.table} SET {sets}, vv=?, updated_at=? WHERE id=?",
            [*vals, V.encode(version), rec["updated_at"], local["id"]])

    def set_vv(self, kind: Kind, local: dict, version: dict) -> None:
        self.c.execute(f"UPDATE {kind.table} SET vv=? WHERE id=?",
                       (V.encode(version), local["id"]))

    def remove(self, kind: Kind, local: dict) -> None:
        self.c.execute(f"DELETE FROM {kind.table} WHERE id=?", (local["id"],))

    def put_tomb(self, kind: Kind, key: str, label: str,
                 version: dict) -> None:
        self.c.execute(
            "INSERT OR REPLACE INTO sync_tombstones (kind, key, vv, label) "
            "VALUES (?, ?, ?, ?)", (kind.name, key, V.encode(version), label))

    def drop_tomb(self, kind: Kind, key: str) -> None:
        self.c.execute("DELETE FROM sync_tombstones WHERE kind=? AND key=?",
                       (kind.name, key))

    def note_conflict(self, kind: Kind, key: str, label: str,
                      theirs: dict | None, their_vv: dict) -> None:
        self.result["conflicts"] += 1
        self.c.execute(
            "INSERT OR REPLACE INTO sync_conflicts "
            "(kind, key, label, theirs, their_vv) VALUES (?, ?, ?, ?, ?)",
            (kind.name, key, label,
             json.dumps(theirs) if theirs else "", V.encode(their_vv)))

    # ---- the merge
    def reconcile(self, kind: Kind, theirs: dict[str, dict],
                  their_tombs: set[str]) -> dict[str, dict]:
        """Deal with a record both instances made separately - the same
        person entered on each, or the same backup restored on each: two
        uids for what a person thinks of as one thing. The two become one
        record under the smaller uid - a rule both sides reach the same
        answer by - and are then compared like any other pair.

        Only a pair neither side has under the other's uid is this case,
        each local record is claimed once, and everything goes in uid
        order, so both sides pair the same two up."""
        local = self.local[kind.name]
        their_keys = set(theirs) | their_tombs
        free: dict[tuple, list[str]] = {}
        for uid in sorted(local):
            if uid not in their_keys:
                free.setdefault(kind.identity(local[uid]), []).append(uid)

        out = {}
        for uid in sorted(theirs):
            rec = theirs[uid]
            waiting = free.get(kind.identity(rec))
            if uid in local or (kind.name, uid) in self.tombs or not waiting:
                out[uid] = rec
                continue
            mine = waiting.pop(0)
            if uid < mine:
                self.c.execute(f"UPDATE {kind.table} SET uid=? WHERE id=?",
                               (uid, local[mine]["id"]))
                local[uid] = {**local.pop(mine), "uid": uid}
                out[uid] = rec
            else:
                out[mine] = {**rec, "uid": mine}
        return out

    def merge(self, kind: Kind, theirs: dict[str, dict],
              their_tombs: dict[str, dict]) -> None:
        """Fold the other side's records and tombstones of one kind into
        the local ones, as vv.decide() says."""
        local, res = self.local[kind.name], self.result
        for key, r in theirs.items():
            mine = local.get(key)
            tomb = self.tombs.get((kind.name, key))
            if mine is not None:
                verdict = V.decide(mine["vv"], True, r["vv"], True,
                                   _same(kind, mine, r))
                if verdict == V.TAKE_THEIRS:
                    self.put(kind, mine, r, r["vv"])
                    res["updated"] += 1
                elif verdict == V.JOIN_BOTH:
                    self.set_vv(kind, mine, V.merge(mine["vv"], r["vv"]))
                elif verdict == V.CONFLICT:
                    self.note_conflict(kind, key, mine["name"], r, r["vv"])
            elif tomb is not None:
                verdict = V.decide(tomb["vv"], False, r["vv"], True, False)
                if verdict == V.TAKE_THEIRS:
                    self.put(kind, None, r, r["vv"])
                    self.drop_tomb(kind, key)
                    res["added"] += 1
                elif verdict == V.CONFLICT:
                    self.note_conflict(kind, key, r["name"], r, r["vv"])
            else:
                self.put(kind, None, r, r["vv"])
                res["added"] += 1

        for key, t in their_tombs.items():
            mine = local.get(key)
            tomb = self.tombs.get((kind.name, key))
            if mine is not None:
                verdict = V.decide(mine["vv"], True, t["vv"], False, False)
                if verdict == V.TAKE_THEIRS:
                    self.remove(kind, mine)
                    self.put_tomb(kind, key, t["label"], t["vv"])
                    res["removed"] += 1
                elif verdict == V.CONFLICT:
                    self.note_conflict(kind, key, mine["name"], None, t["vv"])
            elif tomb is not None:
                verdict = V.decide(tomb["vv"], False, t["vv"], False, True)
                if verdict == V.TAKE_THEIRS:
                    self.put_tomb(kind, key, t["label"], t["vv"])
                elif verdict == V.JOIN_BOTH:
                    self.put_tomb(kind, key, t["label"],
                                  V.merge(tomb["vv"], t["vv"]))
            else:
                # Kept so that it is passed on, and so that a copy of the
                # record arriving late from somewhere is known to be stale.
                self.put_tomb(kind, key, t["label"], t["vv"])

    def resolve(self, kind: Kind, key: str, label: str,
                theirs: dict | None, their_vv: dict,
                keep_theirs: bool) -> None:
        """Keep one side of a conflict, at a version that has seen both
        and is this instance's own new change besides. That last step is
        what keeps two people who settle the same conflict differently,
        one on each instance, from ending up with two different records
        at one version: their choices are concurrent, and so are asked
        about again."""
        mine = self.local[kind.name].get(key)
        tomb = self.tombs.get((kind.name, key))
        seen = mine["vv"] if mine else tomb["vv"] if tomb else {}
        version = V.bump(V.merge(seen, their_vv), self.instance)

        if not keep_theirs:
            if mine:
                self.set_vv(kind, mine, version)
            else:
                self.put_tomb(kind, key, tomb["label"] if tomb else label,
                              version)
        elif theirs is None:
            if mine:
                self.remove(kind, mine)
                self.result["removed"] += 1
            self.put_tomb(kind, key, mine["name"] if mine else label, version)
        else:
            self.put(kind, mine, theirs, version)
            if mine:
                self.result["updated"] += 1
            else:
                self.drop_tomb(kind, key)
                self.result["added"] += 1
