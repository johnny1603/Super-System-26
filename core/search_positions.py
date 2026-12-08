"""WHERE THE CLIENT RANKS, LIVE, FOR URI'S CHAT (the owner, 2026-12-07, client 27 at 22:40).

Uri told a client that a live check of which phrases are on page one was "something I cannot run from here yet" and
sent him to a report. Search Console was connected and live; "which phrases am I on page one for" is every query
with a position under ten. An agent never tells the client he cannot see something the system can read, and never
sends him off to look somewhere himself. The report is a deliverable, not a place to send someone who asked.

`block(client_id)` is what Uri's turn reads (agents/support_agent._load_context, website persona only):
    page_one          every query whose position is 10 or better, best first
    just_off          positions above 10 up to 20 - one push from page one, most searched first
    moved_up/down     the same query in this window and the previous one, by how far it moved
    new_on_page_one   on page one now, not in the previous window
    dropped_off       on page one in the previous window, not now
with the two windows' dates. THE SAME READ the rank table uses (core/rank_tracking.SearchConsoleProvider): two
28-day windows, each cached six hours - never a third call.

WHAT A POSITION IS. Google's AVERAGE position over the window, for searches in Israel - not one search on one day.
The block says so, and Uri says so in a plain sentence when it matters. A query Google recorded too rarely to have a
position is not on any list. Nothing is estimated: no window read -> no list.

Not connected -> {"connected": False}: Uri offers the Search Console card. A read that fails raises; the chat turns
it into its failed topic (the fixed line), never a guessed answer. NEVER RUN LIVE.
"""
from datetime import date, timedelta

SERVICE_NAME = "search_positions"
PAGE_ONE = 10.0
JUST_OFF = 20.0
MOVED_MIN = 1.0             # a move under one place is noise in an average
LIST_MAX = 40
SHORT_MAX = 15


def _provider():
    from core import rank_tracking
    return next(p for p in rank_tracking.PROVIDERS if p.id == "search_console")


def _row(r: dict) -> dict:
    return {"query": str(r.get("query") or ""), "position": round(float(r["position"]), 1),
            "clicks": int(r.get("clicks") or 0), "impressions": int(r.get("impressions") or 0)}


def _clean(by_query: dict) -> dict:
    return {k: _row(r) for k, r in (by_query or {}).items()
            if str(r.get("query") or "").strip() and r.get("position") is not None}


def compare(now: dict, before: dict) -> dict:
    """The lists, from two windows' {normalized query: row}. Pure - the tests run it without any read."""
    now, before = _clean(now), _clean(before)
    page_one = sorted((r for r in now.values() if r["position"] <= PAGE_ONE),
                      key=lambda r: (r["position"], -r["impressions"]))
    just_off = sorted((r for r in now.values() if PAGE_ONE < r["position"] <= JUST_OFF),
                      key=lambda r: (-r["impressions"], r["position"]))
    moves = []
    for key, r in now.items():
        old = before.get(key)
        if old and abs(old["position"] - r["position"]) >= MOVED_MIN:
            moves.append({**r, "before": old["position"], "places": round(old["position"] - r["position"], 1)})
    up = sorted((m for m in moves if m["places"] > 0), key=lambda m: (-m["places"], -m["impressions"]))
    down = sorted((m for m in moves if m["places"] < 0), key=lambda m: (m["places"], -m["impressions"]))
    new_on = [r for r in page_one if not (before.get(_key(r)) and before[_key(r)]["position"] <= PAGE_ONE)]
    dropped = sorted(({**old, "now": now[k]["position"] if k in now else None}
                      for k, old in before.items() if old["position"] <= PAGE_ONE
                      and not (k in now and now[k]["position"] <= PAGE_ONE)),
                     key=lambda r: -r["impressions"])
    return {"queries_with_a_position": len(now), "on_page_one": len(page_one),
            "page_one": page_one[:LIST_MAX], "just_off_page_one": just_off[:SHORT_MAX],
            "moved_up": up[:SHORT_MAX], "moved_down": down[:SHORT_MAX],
            "new_on_page_one": new_on[:SHORT_MAX], "dropped_off_page_one": dropped[:SHORT_MAX],
            "previous_window_read": bool(before)}


def _key(row: dict) -> str:
    from core.rank_tracking import normalize_keyword
    return normalize_keyword(row["query"])


def block(client_id: int) -> dict:
    """What Uri reads. Raises what the Search Console read raises."""
    from core import search_console_service
    provider = _provider()
    from core import voice_mode
    if not provider.is_connected(client_id):
        return {"connected": False}
    lag, days = provider.DATA_LAG_DAYS, provider.WINDOW_DAYS
    end = date.today() - timedelta(days=lag)
    before_end = end - timedelta(days=days)
    provider.get_positions(client_id, [])
    now = (provider._cache.get((client_id, end.isoformat())) or (0, {}))[1]
    voice_mode.narrate("search_phrases", n=len(_clean(now)))   # in a call: said while he works (nothing outside one)
    try:
        provider.get_positions(client_id, [], as_of=before_end.isoformat())
        before = (provider._cache.get((client_id, before_end.isoformat())) or (0, {}))[1]
    except Exception as e:                     # this window still answers; "what moved" is then not known
        print(f"[{SERVICE_NAME}] client {client_id}: the previous window was not read ({type(e).__name__})")
        before = {}
    out = compare(now, before)
    voice_mode.narrate("page_one", n=out.get("on_page_one") or 0)
    return {"connected": True, "source": "Google Search Console, read live for this conversation",
            "position_is": "Google's AVERAGE position over the window, searches in Israel",
            "window": {"from": (end - timedelta(days=days - 1)).isoformat(), "to": end.isoformat()},
            "previous_window": {"from": (before_end - timedelta(days=days - 1)).isoformat(),
                                "to": before_end.isoformat()},
            "country": search_console_service.COUNTRY, **out}


RULE = """
LIVE POSITIONS ('search_positions', 2026-12-07). When it is present and connected, it IS the live answer to every
question about where the site ranks: which phrases are on page one (page_one), what moved since last time
(moved_up / moved_down / new_on_page_one / dropped_off_page_one, against previous_window), and what sits just off
page one (just_off_page_one - the nearest wins). Answer IN THE CONVERSATION, in plain sentences, naming the phrases
and their positions: "you are on page one for 7 phrases - the strongest is ... at position 3". A position is Google's
average over the window (say so once, simply, when it matters). NEVER send the client to a report, a document, a
file or a tool to look for himself - the report is a deliverable, not where an answer lives - and never say this is
something you cannot check or run from here. connected false: offer the Search Console card; that is the only thing
missing. An empty list is an answer too ("no phrase is on page one yet; the closest are ...")."""
