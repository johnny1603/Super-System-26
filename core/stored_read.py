"""Nothing on a client page waits for a third party (the owner, 2026-12-05).

A page shows the LAST value we read, with the time it was read, at once - and
the next read happens behind it. `read(key, fetch, max_age)`:

- a value read less than `max_age` seconds ago        -> returned as it is;
- an older value                                      -> returned as it is, with
  its own (old) time, and ONE refresh starts in the background;
- no value yet (the first read on this instance)      -> `wait_first=True`: read
  now, this once; `wait_first=False`: `not_measured`, and the read starts
  behind it.

HONESTY. Every answer carries `at` (UTC) and `at_israel`: a stored value is
never presented as live - the page shows the time. A read that failed is
`not_measured` with the reason, never an old number dressed as new and never a
guess; a background refresh that fails leaves the old value under its old time.

WHERE IT IS KEPT. In this instance's memory only, on purpose: the values are
account figures (some of them read from Google), and a second copy at rest
would be one more place the privacy promises have to reach
(core/google_data_purge). A new instance reads once and then serves from here.

Request-based CPU: a background thread moves only while some request is in
flight on the instance. The page that started it is itself several requests,
and the next page view finishes it; the value's time says how old it is.
"""
import threading
import time
from datetime import datetime, timezone

SERVICE_NAME = "stored_read"
MAX_ENTRIES = 2000

_values = {}            # key -> {"value", "t" (monotonic-free wall seconds), "at" (iso UTC)}
_busy = set()           # keys with a refresh in flight (one at a time a key)
_lock = threading.Lock()


def _israel(at: str) -> str:
    try:
        from core import clock
        moment, used = clock.in_zone(at, clock.DEFAULT_ZONE)
        return moment.isoformat(timespec="seconds") if moment is not None and used == clock.DEFAULT_ZONE else ""
    except Exception:
        return ""


def _out(hit: dict, state: str, refreshing: bool) -> dict:
    return {"value": hit["value"], "state": state, "at": hit["at"], "at_israel": _israel(hit["at"]), "refreshing": refreshing}


def _keep(key: str, value) -> dict:
    hit = {"value": value, "t": time.time(), "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with _lock:
        if len(_values) >= MAX_ENTRIES and key not in _values:
            for old in sorted(_values, key=lambda k: _values[k]["t"])[:MAX_ENTRIES // 10]:
                _values.pop(old, None)
        _values[key] = hit
    return hit


def _refresh(key: str, fetch):
    try:
        _keep(key, fetch())
    except Exception as e:
        # the old value stays, under its old time; nothing is invented in its place
        print(f"[{SERVICE_NAME}] background read of {key} failed ({type(e).__name__})")
    finally:
        with _lock:
            _busy.discard(key)


def _start(key: str, fetch) -> bool:
    with _lock:
        if key in _busy:
            return True
        _busy.add(key)
    threading.Thread(target=_refresh, args=(key, fetch), daemon=True, name=f"stored-read:{key}"[:60]).start()
    return True


def read(key: str, fetch, max_age: float, wait_first: bool = True) -> dict:
    """{"value", "state": "stored" | "measured_now" | "not_measured", "at",
    "at_israel", "refreshing"} (+ "reason" when not measured). Never raises."""
    with _lock:
        hit = _values.get(key)
    if hit:
        if time.time() - hit["t"] <= max_age:
            return _out(hit, "stored", False)
        return _out(hit, "stored", _start(key, fetch))
    if not wait_first:
        _start(key, fetch)
        return {"value": None, "state": "not_measured", "reason": "first_read_in_progress", "at": "", "at_israel": "",
                "refreshing": True}
    try:
        return _out(_keep(key, fetch()), "measured_now", False)
    except Exception as e:
        print(f"[{SERVICE_NAME}] read of {key} failed ({type(e).__name__})")
        return {"value": None, "state": "not_measured", "reason": type(e).__name__, "at": "", "at_israel": "", "refreshing": False}


def forget(prefix: str = ""):
    """Drop what is kept under a key prefix (tests; a client whose account just changed)."""
    with _lock:
        for key in [k for k in _values if k.startswith(prefix)]:
            _values.pop(key, None)
