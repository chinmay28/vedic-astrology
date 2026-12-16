"""peersync.py - keeping two Janma Kundalis holding the same charts and
places: the carrying.

Each instance is whole by itself: it has its own database and goes on
working when the other is switched off. One of the two is given the
other's address (`pair`); from then on it calls every `interval` seconds
and the pair exchange what they hold. What to do with what arrives -
which copy is newer, what was deleted, what both sides changed and so
has to be asked about - is syncstore.py's; this module only carries.

Contract:
    * An exchange is one request. The caller sends its state; the other
      side folds it in and answers with its own, which by then includes
      what it just took; the caller folds that in. Either half may be
      repeated or lost without harm, so an instance that was down simply
      catches up at the next exchange that succeeds.
    * Only the calling side needs the other's address, and only the
      called side needs to be reachable - an instance bound to
      127.0.0.1 can still be the one that calls.
    * The other instance being off is a status (`last_error`), never an
      exception out of the loop and never a reason to stop serving.
    * Stdlib only (urllib), with a timeout on every call. The call goes
      straight to the address given: a LAN peer is not behind whatever
      proxy the environment names.
    * Nothing the app needs is held across the network: not
      service._LOCK, and not a SQLite transaction - the state is read,
      the connection closed, the request made, and the answer applied in
      a transaction of its own. (The one lock that is held serialises
      this instance's own outgoing calls and nothing else.)
    * The loop is a daemon thread. It never blocks shutdown; a merge cut
      off by the process ending is a transaction that never committed.
    * This and geocode.py are the only modules that make an outbound
      call, and this one makes none until somebody pairs it.

There is no authentication here because there is none anywhere in the
web app: whoever can reach the port can already read and write every
chart. Pair only across a network you would open the app on.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import syncstore
from .store import Store

# The version of what an exchange carries. Two instances that disagree
# about it do not sync until they run the same Janma Kundali.
FORMAT = 1
EXCHANGE_PATH = "/api/sync/exchange"
DEFAULT_INTERVAL = 30.0     # seconds between calls to the paired instance
DEFAULT_PORT = 8777         # assumed for a peer address that names none
TIMEOUT = 15                # seconds, per network operation
MAX_ENVELOPE = 8 << 20      # the same cap the server puts on a request
SETTING_PEER = "sync_peer"  # where the paired address is kept, in the DB


class SyncError(Exception):
    """Syncing could not happen; the message is meant for the GUI."""


class NoPeer(SyncError):
    def __init__(self) -> None:
        super().__init__(
            "this Janma Kundali is not set to sync with another")


class FormatError(SyncError):
    def __init__(self) -> None:
        super().__init__("the two Janma Kundalis are different versions "
                         "and cannot sync; update both")


class SelfPeer(SyncError):
    def __init__(self) -> None:
        super().__init__("that address is this Janma Kundali itself, or a "
                         "copy of its database")


class Unreachable(SyncError):
    """The other instance did not answer, or not like a Janma Kundali."""


def normalize_url(address: str) -> str:
    """What a person types for another Janma Kundali - a name, an
    address, with or without a port or a scheme - as the base URL to
    call. ValueError, with a message for the GUI, where it is none."""
    address = (address or "").strip()
    if not address:
        raise ValueError("the other Janma Kundali's address is needed")
    if "://" not in address:
        address = "http://" + address
    bad = ValueError("that is not an address Janma Kundali can call: try "
                     "raspberrypi.local or 192.168.1.5:8777")
    try:
        parts = urlsplit(address)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise bad from None
    if not host or parts.scheme not in ("http", "https") \
            or any(ch.isspace() for ch in host):
        raise bad
    if ":" in host:                               # an IPv6 literal
        host = f"[{host}]"
    if port is None and parts.scheme == "http":
        port = DEFAULT_PORT
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def default_name() -> str:
    """What this instance calls itself to the other: `$KUNDALI_NAME`, or
    the machine's hostname."""
    return (os.environ.get("KUNDALI_NAME") or "").strip()[:80] \
        or socket.gethostname()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class PeerSync:
    """Syncs one store with one other instance. One per server."""

    def __init__(self, store: Store, name: str | None = None,
                 interval: float = DEFAULT_INTERVAL, log=None) -> None:
        self.store = store
        self.name = name or default_name()
        self.interval = interval
        self._log = log or (lambda msg: None)
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        self._state = threading.Lock()      # guards the four below
        self._peer_name = ""
        self._last_sync_at: str | None = None
        self._called = False                # the last exchange was a call in
        self._last_error = ""
        self._calling = threading.Lock()    # one outgoing exchange at a time
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------- public API
    def receive(self, envelope) -> dict:
        """The called side of an exchange: fold in what the caller sent
        and return this instance's envelope for the caller to fold in."""
        self._apply(envelope, called=True)
        return self._envelope()

    def sync(self) -> None:
        """Call the paired instance once. NoPeer where there is none;
        any other SyncError is also remembered as `last_error`."""
        peer = self.peer()
        if not peer:
            raise NoPeer()
        try:
            self._exchange(peer)
        except SyncError as exc:
            self._set(last_error=str(exc))
            raise
        self._set(last_error="")

    def pair(self, address: str) -> None:
        """Set the instance to sync with. The pairing is kept only if a
        first exchange works, so a wrong address is heard about now
        rather than found in a log. ValueError for an address that is
        none; SyncError where the exchange failed."""
        url = normalize_url(address)
        self._exchange(url)
        self.store.set_setting(SETTING_PEER, url)
        self._set(last_error="")

    def unpair(self) -> None:
        """Stop calling the other. Nothing either holds is removed, and
        the other may still call this one."""
        self.store.set_setting(SETTING_PEER, "")
        # What it said about the other was about the pairing just ended;
        # if the other still calls, it will say so again.
        self._set(last_error="", peer_name="", last_sync_at=None,
                  called=False)

    def resolve(self, kind: str, key: str, keep_theirs: bool) -> dict:
        """Settle a conflict by keeping this instance's copy or the
        other's, and call the peer soon after so that it hears.
        LookupError where there is no such conflict."""
        result = syncstore.resolve(self.store, kind, key, keep_theirs)
        self.kick()
        return result

    def peer(self) -> str:
        """The address this instance calls, or ''."""
        return self.store.setting(SETTING_PEER)

    def status(self) -> dict:
        """Where syncing stands, for the GUI."""
        with self._state:
            out = {"peer_name": self._peer_name,
                   "last_sync_at": self._last_sync_at,
                   "called": self._called,
                   "last_error": self._last_error}
        # `peer` is empty where this instance calls nobody - which is
        # also how the called side of a pair looks; `called` is whether
        # the last exchange that worked was the other one calling.
        return {"name": self.name, "peer": self.peer(), **out,
                "interval": self.interval,
                "conflicts": syncstore.conflicts(self.store)}

    def kick(self) -> None:
        """Ask the loop to call the peer now rather than at the next
        interval - after a local change, say. Never blocks."""
        self._wake.set()

    def start(self) -> None:
        """Start the loop, as a daemon thread. An instance with no peer
        costs a settings read each interval and nothing else."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="kundali-peersync")
            self._thread.start()

    def stop(self) -> None:
        """Tell the loop to end. Does not wait for it: it is a daemon
        thread, and an exchange in flight is safe to abandon."""
        self._stopped.set()
        self._wake.set()

    # ---------------------------------------------------------- insides
    def _set(self, **changes) -> None:
        with self._state:
            for key, value in changes.items():
                setattr(self, "_" + key, value)

    def _run(self) -> None:
        said = ""
        while not self._stopped.is_set():
            try:
                self.sync()
                problem = ""
            except NoPeer:
                problem = ""
            except SyncError as exc:
                problem = str(exc)
            except Exception as exc:                    # noqa: BLE001
                # A loop that dies is a pair that silently stops syncing.
                problem = f"{type(exc).__name__}: {exc}"
                self._set(last_error=problem)
            # The other instance being off is the ordinary case this
            # exists for: say so once, not every half minute.
            if problem != said:
                self._log(f"sync: {problem}" if problem else
                          "sync: back in touch with the other Janma Kundali")
                said = problem
            self._wake.wait(self.interval)
            self._wake.clear()

    def _envelope(self) -> dict:
        return {"format": FORMAT, "app": "janma-kundali", "name": self.name,
                "state": syncstore.export_state(self.store)}

    def _apply(self, envelope, called: bool = False) -> dict:
        """Fold the other side's envelope in."""
        if not isinstance(envelope, dict) \
                or envelope.get("format") != FORMAT \
                or not isinstance(envelope.get("state"), dict):
            raise FormatError()
        try:
            result = syncstore.apply_state(self.store, envelope["state"])
        except syncstore.SelfError:
            raise SelfPeer() from None
        except ValueError:
            raise FormatError() from None
        self._set(peer_name=str(envelope.get("name") or "")[:80],
                  last_sync_at=_now(), called=called)
        if syncstore.changed(result) or result["conflicts"]:
            self._log("sync: took changes from "
                      f"{envelope.get('name') or 'the other Janma Kundali'}: "
                      + ", ".join(f"{k} {v}" for k, v in result.items()))
        return result

    def _exchange(self, url: str) -> None:
        """The calling side: send, then fold in the answer."""
        with self._calling:
            self._apply(self._post(url, self._envelope()))

    def _post(self, url: str, envelope: dict):
        req = urllib.request.Request(
            url + EXCHANGE_PATH, data=json.dumps(envelope).encode(),
            method="POST", headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=TIMEOUT) as res:
                data = res.read(MAX_ENVELOPE + 1)
        except urllib.error.HTTPError as err:
            raise self._refused(url, err) from None
        except (OSError, ValueError, http.client.HTTPException) as err:
            # URLError, a timeout, a reset, an answer that is not HTTP
            reason = getattr(err, "reason", None) or err
            raise Unreachable("could not reach the Janma Kundali at "
                              f"{url}: {reason}") from None
        try:
            if len(data) > MAX_ENVELOPE:
                raise ValueError("too large")
            return json.loads(data)
        except ValueError:
            raise Unreachable(
                f"{url} did not answer like a Janma Kundali") from None

    @staticmethod
    def _refused(url: str, err: urllib.error.HTTPError) -> SyncError:
        """Why the other side said no, as something to show a person."""
        try:
            message = json.loads(err.read(1 << 16)).get("error") or ""
        except (OSError, ValueError, AttributeError):
            message = ""
        for known in (SelfPeer(), FormatError()):
            if message == str(known):
                return known
        if err.code in (404, 405) and message in ("", "no such endpoint"):
            return Unreachable(f"the Janma Kundali at {url} is too old to "
                               "sync with; update it")
        if message:
            return Unreachable(f"the other Janma Kundali said: {message}")
        return Unreachable(f"the Janma Kundali at {url} answered "
                           f"HTTP {err.code}")
