"""vv.py - version vectors, and the verdict on two copies of one record.

Contract:
    * Pure: no I/O, no SQLite, no clock. Everything here is a function
      of its arguments, which is what lets the whole table be tested
      case by case.
    * A version vector is a plain `dict[str, int]`: for each Janma
      Kundali instance that has changed a record, how many changes it
      has made. It is what lets two instances that were out of touch
      tell "you have a newer copy than mine" from "we both changed it",
      which a clock or a single counter cannot.
    * No function changes its arguments.
    * `decide()` is the only place the question "what happens to this
      record" is answered. syncstore.py does what it says.
"""
from __future__ import annotations

import json

# How one version stands to another.
EQUAL = "equal"              # the same changes have been seen by both
NEWER = "newer"              # a has seen everything b has, and more
OLDER = "older"              # b has seen everything a has, and more
CONCURRENT = "concurrent"    # each has a change the other has not seen

# What to do about a record both sides know of.
KEEP_MINE = "keep-mine"      # theirs is the same or older
TAKE_THEIRS = "take-theirs"  # theirs has seen everything mine has, and more
JOIN_BOTH = "join-both"      # changed on both sides, to the same thing
CONFLICT = "conflict"        # changed on both sides, differently


def compare(a: dict, b: dict) -> str:
    """How `a` stands to `b`."""
    ahead = any(n > b.get(k, 0) for k, n in a.items())
    behind = any(n > a.get(k, 0) for k, n in b.items())
    if ahead and behind:
        return CONCURRENT
    if ahead:
        return NEWER
    if behind:
        return OLDER
    return EQUAL


def merge(a: dict, b: dict) -> dict:
    """A version that has seen everything either `a` or `b` has."""
    out = dict(a)
    for k, n in b.items():
        if n > out.get(k, 0):
            out[k] = n
    return out


def bump(a: dict, instance: str) -> dict:
    """`a` with one more change by `instance`."""
    out = dict(a)
    out[instance] = out.get(instance, 0) + 1
    return out


def encode(a: dict) -> str:
    return json.dumps(a, sort_keys=True, separators=(",", ":"))


def decode(raw) -> dict:
    """Never fails over a damaged column or a peer's odd payload: what is
    not a version is the empty one, which everything is newer than."""
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, n in raw.items():
        if isinstance(k, str) and k and isinstance(n, int) \
                and not isinstance(n, bool) and n > 0:
            out[k] = n
    return out


def decide(mine: dict, mine_live: bool, theirs: dict, theirs_live: bool,
           same: bool) -> str:
    """Compare the two copies of one record.

    `*_live` is whether that side still has the record rather than a
    tombstone; `same` is whether two live copies say the same thing (it
    is not looked at unless both are live).

        theirs is newer                      -> TAKE_THEIRS
        theirs is equal or older             -> KEEP_MINE
        concurrent, both deleted             -> JOIN_BOTH
        concurrent, both live, same content  -> JOIN_BOTH
        concurrent, both live, different     -> CONFLICT
        concurrent, one live and one deleted -> CONFLICT
    """
    order = compare(theirs, mine)
    if order == NEWER:
        return TAKE_THEIRS
    if order == CONCURRENT:
        if mine_live == theirs_live and (not mine_live or same):
            return JOIN_BOTH
        return CONFLICT
    return KEEP_MINE
