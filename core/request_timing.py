"""How long each data request of a client page takes ON THE SERVER - measured, not guessed
(the owner, 2026-12-05: "client pages load fast as a shell, the real data takes long seconds").

Every request to /api/ is timed in the one HTTP middleware (core/api_server) and kept here, per route, in this
instance's memory: the last RING durations, and separately the durations of requests that arrived after the instance
had been idle (no request for IDLE_SECONDS) or as the instance's very first request. Each answer also carries a
`Server-Timing: app;dur=<ms>` header, so the browser's network panel shows the same figure beside the total.

`report()` is the table: per client page, every data request with its count, median, worst and its after-idle times.
Read by the owner only (`GET /api/admin/request-timing`, `scripts/page_speed_report.sh`).

THE EVENT LOOP. A handler written `async def` that does blocking work stops the whole instance from even starting
other requests, and that wait happens BEFORE a request is timed here. So the loop itself is watched: a sampler
measures how late a 250 ms sleep wakes while a request is in flight (`loop`). A large figure there means requests
queued behind one blocking handler - time the per-route figures do not show.

LIMITS. Memory of ONE instance: with several instances the table is the one that answered. Nothing is stored at rest;
a new instance starts empty. Durations and route templates only - never a client id, a query string or a body.
"""
import statistics
import threading
import time
from collections import deque
from datetime import datetime, timezone

RING = 200                      # durations kept per route
IDLE_SECONDS = 300              # a request after this long with none before it = "after idle"
LAG_SAMPLE_SECONDS = 0.25
LAG_NOTED_MS = 100              # a loop wake-up later than this is counted

# The data requests each client page makes (dashboard/client/index.html). A request that is not listed is shown
# under "other" - the table never hides what really arrived.
PAGES = {
    "home": ["/api/dashboard", "/api/client/billing", "/api/client/suggestions", "/api/client/connection-help",
             "/api/client/home-focus", "/api/client/journey", "/api/client/connection-checklist", "/api/client/governance",
             "/api/client/content-plan", "/api/client/interview/state", "/api/client-chat/unread", "/api/client-chat/history",
             "/api/client/actions", "/api/client/login-moment", "/api/client/feature-announcement",
             "/api/client/connection-nudge", "/api/client/tools", "/api/gtm/connection", "/api/client/store", "/api/client/crm"],
    "performance": ["/api/client/performance", "/api/client/seo-report", "/api/client/seo-audit"],
    "leads": ["/api/client/leads", "/api/client/lead-capture"],
    "social": ["/api/client/social"],
    "media": ["/api/client/media-assets", "/api/client/media-inventory", "/api/client/drive-folders"],
    "google": ["/api/client/google"],
    "landing": ["/api/client/landing-pages"],
    "brand": ["/api/client/brand-identity", "/api/client/branding"],
    "avatars": ["/api/client/avatars"],
}
TARGET_REQUEST_MS = 800         # the owner's target for one data request, warm

_lock = threading.Lock()
_routes = {}                    # "GET /api/x" -> {"ms": deque, "idle": deque, "n": int, "errors": int}
_state = {"started": time.time(), "last": 0.0, "requests": 0, "in_flight": 0, "sampler": False}
_lag = {"samples": 0, "late": 0, "worst_ms": 0.0, "worst_at": ""}


def begin() -> dict:
    """Called when a request enters. The ticket says whether it arrived after idle."""
    now = time.time()
    with _lock:
        first = _state["requests"] == 0
        idle = first or (now - _state["last"]) >= IDLE_SECONDS
        _state["requests"] += 1
        _state["last"] = now
        _state["in_flight"] += 1
    return {"t": time.perf_counter(), "after_idle": idle, "first": first}


def end(ticket: dict, method: str, route: str, status: int) -> float:
    """Called when the answer is ready. Returns the server time in ms. Only /api/ routes are kept."""
    ms = round((time.perf_counter() - ticket["t"]) * 1000, 1)
    with _lock:
        _state["in_flight"] = max(0, _state["in_flight"] - 1)
        _state["last"] = time.time()
        if route.startswith("/api/") and not route.startswith("/api/admin/request-timing"):
            row = _routes.setdefault(f"{method} {route}", {"ms": deque(maxlen=RING), "idle": deque(maxlen=20), "n": 0, "errors": 0})
            row["n"] += 1
            row["errors"] += 1 if int(status or 0) >= 500 else 0
            (row["idle"] if ticket["after_idle"] else row["ms"]).append(ms)
    return ms


def abandon(ticket: dict):
    with _lock:
        _state["in_flight"] = max(0, _state["in_flight"] - 1)


def note_lag(lag_ms: float, in_flight: bool):
    """One sample of the event loop: how late a short sleep woke. Counted only while a request was in flight
    (an instance with no request is frozen by the platform, and that is not a blocked loop)."""
    if not in_flight:
        return
    with _lock:
        _lag["samples"] += 1
        if lag_ms >= LAG_NOTED_MS:
            _lag["late"] += 1
        if lag_ms > _lag["worst_ms"]:
            _lag["worst_ms"] = round(lag_ms, 1)
            _lag["worst_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")


def in_flight() -> bool:
    return _state["in_flight"] > 0


def claim_sampler() -> bool:
    """True exactly once an instance: the caller starts the loop sampler."""
    with _lock:
        if _state["sampler"]:
            return False
        _state["sampler"] = True
        return True


def reset():
    with _lock:
        _routes.clear()
        _lag.update(samples=0, late=0, worst_ms=0.0, worst_at="")


def _figures(values) -> dict:
    values = sorted(values)
    if not values:
        return {"n": 0, "median_ms": None, "worst_ms": None}
    return {"n": len(values), "median_ms": round(statistics.median(values), 1), "worst_ms": values[-1]}


def _page_of(route: str) -> str:
    path = route.split(" ", 1)[1]
    for page, routes in PAGES.items():
        if path in routes:
            return page
    return "other"


def report(prefix: str = "/api/") -> dict:
    """The table. Warm figures and after-idle figures are separate: an after-idle request is never in the median."""
    with _lock:
        rows = {route: {"ms": list(r["ms"]), "idle": list(r["idle"]), "n": r["n"], "errors": r["errors"]} for route, r in _routes.items()}
        state, lag = dict(_state), dict(_lag)
    pages = {}
    for route, r in sorted(rows.items()):
        if not route.split(" ", 1)[1].startswith(prefix):
            continue
        warm = _figures(r["ms"])
        line = {"route": route, "requests": r["n"], "errors": r["errors"], "warm": warm,
                "after_idle_ms": r["idle"], "over_target": bool(warm["worst_ms"] is not None and warm["worst_ms"] > TARGET_REQUEST_MS)}
        pages.setdefault(_page_of(route), []).append(line)
    for lines in pages.values():
        lines.sort(key=lambda l: -(l["warm"]["median_ms"] or 0))
    import os
    return {"instance": os.environ.get("K_REVISION", ""), "one_instance_only": True,
            "instance_started_at": datetime.fromtimestamp(state["started"], timezone.utc).isoformat(timespec="seconds"),
            "requests_seen": state["requests"], "idle_seconds": IDLE_SECONDS, "target_request_ms": TARGET_REQUEST_MS,
            "pages": pages,
            "page_use": sorted(({"page": p, "requests": sum(l["requests"] for l in lines)} for p, lines in pages.items()),
                               key=lambda x: -x["requests"]),
            "loop": {**lag, "noted_from_ms": LAG_NOTED_MS,
                     "meaning": "how late the server's event loop woke while a request was in flight; a large figure "
                                "= requests queued behind one blocking handler, before their own time was measured"}}
