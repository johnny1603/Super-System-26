"""Keyword rank tracking for the client Performance page's organic section.

## Providers

One interface, several sources. A provider answers
`get_positions(client_id, keywords, as_of=None)` with
{keyword: {"position": float | None, "date": "YYYY-MM-DD" | None}} and declares
`capabilities` = {exact_rank, history, competitors, clicks_impressions}.

Registered now, NONE of them connected:
- "seo_pro"        — uallak's ONE shared professional SEO vendor account
                     (owner-controlled; its cost is inside the fixed organic
                     price). Will read its key from SEO_PRO_API_KEY. Not
                     implemented: no vendor is called and no key is added.
- "search_console" — Google Search Console (average position, clicks and
                     impressions). Built for Google verification ROUND 2 and
                     OFF until SEARCH_CONSOLE_ENABLED is set (its scope,
                     webmasters.readonly, is not requested before that).
- "none"           — the explicit "no source" provider.

## Display rules (enforced here, not in the page)

- The best source per keyword wins, by PROVIDERS order; sources are NEVER
  averaged together.
- A source without exact_rank reports an AVERAGE position — the row says so
  ("average position"), it is never presented as an exact rank.
- Clients never see vendor names: a source is shown by its generic label.

## Target keywords

Two sources, read in this order (get_target_keywords):
1. the table `client_target_keywords` (migrations/2026-10-18-client-target-keywords.sql,
   PROPOSED, not applied by us) — the owner's own list, when it exists and has rows;
2. else the phrases the CLIENT APPROVED: the agreed quarter goals' keywords
   (core/quarter_goals) and the approved set of the organic keyword research
   (core/organic_plan.approved_keywords). Read at page time, never copied into
   a table, so the two cannot drift. Phrases the client only suggested, and
   phrases an audit found or derived, are NOT targets.
Neither → "no keywords yet", never an error. No migration is needed for (2).

## What a Search Console read says about itself

`SearchConsoleProvider.last_read[client_id]`: the window, the country, how
many rows came back, whether the read came back FULL (the row limit — the
list may be cut), and which target phrases found no query with the same text
(matching is exact text after case/space normalisation, nothing fuzzy). It is
logged on every uncached read and shown to the owner (core/round2_first_read).

Soft cap: more than TARGET_KEYWORDS_SOFT_CAP keywords raises an ADMIN alert
only (deduped). It blocks nothing and is never shown to the client.
"""
import os

SERVICE_NAME = "rank_tracking"

TARGET_KEYWORDS_SOFT_CAP = int(os.environ.get("TARGET_KEYWORDS_SOFT_CAP", "30"))
SOFT_CAP_ALERT_DAYS = 7
TARGET_KEYWORDS_TABLE = "client_target_keywords"
DEFAULT_TARGET_POSITION = 1
TOP_QUERIES = 25                  # how many of the site's real search terms the Performance page lists


class RankProvider:
    id = "none"
    # Generic, vendor-free label key (the page translates it)
    label_key = "source_none"
    capabilities = {"exact_rank": False, "history": False,
                    "competitors": False, "clicks_impressions": False}

    def is_connected(self, client_id: int) -> bool:
        return False

    def get_positions(self, client_id: int, keywords: list, as_of: str = None) -> dict:
        return {k: {"position": None, "date": None} for k in keywords}


class SeoProProvider(RankProvider):
    """The shared uallak vendor account. Reads its key from ENV_KEY once
    implemented; until then it is never connected and never calls out."""
    id = "seo_pro"
    label_key = "source_pro"
    ENV_KEY = "SEO_PRO_API_KEY"
    capabilities = {"exact_rank": True, "history": True,
                    "competitors": True, "clicks_impressions": False}

    def is_connected(self, client_id: int) -> bool:
        return False  # not implemented — no vendor call exists yet

    def get_positions(self, client_id: int, keywords: list, as_of: str = None) -> dict:
        raise NotImplementedError("seo_pro rank provider is not implemented yet")


class SearchConsoleProvider(RankProvider):
    """Google Search Console (core/search_console_service, scope
    webmasters.readonly) — Google verification ROUND 2, behind
    SEARCH_CONSOLE_ENABLED (off by default: never connected, never calls).

    Reads the client's chosen property (client_accounts platform
    'search_console', account_id=siteUrl) for a 28-day window ending
    `as_of` (default: DATA_LAG_DAYS ago — Search Console's final data trails
    by ~3 days) and matches each TARGET keyword to the search query with the
    same normalized text. Position is Google's AVERAGE position; clicks and
    impressions ride along. Readings are cached CACHE_SECONDS per window."""
    id = "search_console"
    label_key = "source_search_console"
    capabilities = {"exact_rank": False, "history": True,
                    "competitors": False, "clicks_impressions": True}
    WINDOW_DAYS = 28
    DATA_LAG_DAYS = 3
    CACHE_SECONDS = 6 * 3600

    def __init__(self):
        self._cache = {}
        self.last_read = {}

    def _connection(self, client_id: int) -> dict:
        from agents.client_agent import _db
        from core.secrets_vault import hydrate
        rows = (_db().table("client_accounts").select("*").eq("client_id", client_id)
                .eq("platform", self.id).eq("status", "active").order("id", desc=True)
                .limit(1).execute().data or [])
        return hydrate(rows[0]) if rows else {}

    def is_connected(self, client_id: int) -> bool:
        from core.round2_flags import search_console_enabled
        if not search_console_enabled():
            return False
        conn = self._connection(client_id)
        return bool(conn.get("access_token") and conn.get("account_id"))

    def get_positions(self, client_id: int, keywords: list, as_of: str = None) -> dict:
        import time
        from datetime import date, timedelta
        from core import search_console_service
        end = date.fromisoformat(as_of) if as_of else date.today() - timedelta(days=self.DATA_LAG_DAYS)
        start = end - timedelta(days=self.WINDOW_DAYS - 1)
        key = (client_id, end.isoformat())
        hit = self._cache.get(key)
        if hit and hit[0] > time.time() - self.CACHE_SECONDS:
            by_query = hit[1]
        else:
            conn = self._connection(client_id)
            rows = search_console_service.query_by_keyword(conn["access_token"], conn["account_id"],
                                                           start.isoformat(), end.isoformat())
            by_query = {normalize_keyword(r["query"]): r for r in rows}
            self._cache[key] = (time.time(), by_query)
            full = len(rows) >= search_console_service.ROW_LIMIT
            missing = [k for k in keywords if normalize_keyword(k) not in by_query]
            if as_of is None:
                self.last_read[client_id] = {
                    "property": conn["account_id"], "from": start.isoformat(), "to": end.isoformat(),
                    "country": search_console_service.COUNTRY, "rows": len(rows),
                    "row_limit": search_console_service.ROW_LIMIT, "row_limit_hit": full,
                    "target_phrases": len(keywords), "matched": len(keywords) - len(missing), "no_match": missing}
            if full:
                print(f"[{SERVICE_NAME}] client {client_id}: the Search Console read {start}..{end} came back FULL "
                      f"({len(rows)} rows = the row limit): queries beyond it were not read")
            print(f"[{SERVICE_NAME}] client {client_id}: Search Console {start}..{end} ({search_console_service.COUNTRY}): "
                  f"{len(rows)} queries; {len(missing)} of {len(keywords)} target phrases found no query with the same text")
        out = {}
        for keyword in keywords:
            row = by_query.get(normalize_keyword(keyword))
            out[keyword] = ({"position": round(float(row["position"]), 1), "date": end.isoformat(),
                             "clicks": int(row.get("clicks") or 0),
                             "impressions": int(row.get("impressions") or 0)}
                            if row and row.get("position") is not None
                            else {"position": None, "date": None})
        return out

    def top_queries(self, client_id: int, limit: int = None) -> dict:
        """What people ACTUALLY searched when the site appeared (2026-12-06): the queries of the same 28-day read,
        most impressions first - the term, impressions, clicks, average position. It needs no target phrase: a
        client with nothing approved yet still sees what Search Console recorded. The same read and cache as
        `get_positions` (never a second call for one window). Raises what the read raises."""
        from datetime import date, timedelta
        from core import search_console_service
        limit = limit or TOP_QUERIES
        end = date.today() - timedelta(days=self.DATA_LAG_DAYS)
        start = end - timedelta(days=self.WINDOW_DAYS - 1)
        self.get_positions(client_id, [])                      # fills the cache for this window when it is cold
        by_query = (self._cache.get((client_id, end.isoformat())) or (0, {}))[1]
        found = [r for r in by_query.values() if str(r.get("query") or "").strip()]
        found.sort(key=lambda r: (-int(r.get("impressions") or 0), -int(r.get("clicks") or 0), str(r.get("query"))))
        return {"rows": [{"query": str(r["query"]), "impressions": int(r.get("impressions") or 0),
                          "clicks": int(r.get("clicks") or 0),
                          "position": round(float(r["position"]), 1) if r.get("position") is not None else None}
                         for r in found[:limit]],
                "total": len(found), "shown": min(len(found), limit), "from": start.isoformat(), "to": end.isoformat(),
                "days": self.WINDOW_DAYS, "country": search_console_service.COUNTRY,
                "row_limit_hit": len(found) >= search_console_service.ROW_LIMIT, "source": self.label_key}

    def forget(self, client_id: int):
        for key in [k for k in self._cache if k[0] == client_id]:
            self._cache.pop(key, None)
        self.last_read.pop(client_id, None)


def normalize_keyword(text: str) -> str:
    """Case and whitespace don't make a different keyword."""
    return " ".join(str(text or "").lower().split())


# Preference order = "best source" order
PROVIDERS = [SeoProProvider(), SearchConsoleProvider(), RankProvider()]


def _table_keywords(client_id: int):
    """The owner's table rows, or None when the table cannot be read (not
    applied yet). The seam the tests replace."""
    try:
        from agents.client_agent import _db
        rows = (_db().table(TARGET_KEYWORDS_TABLE).select("keyword,target_position,created_at")
                .eq("client_id", client_id).order("created_at").execute().data or [])
    except Exception as e:
        print(f"[{SERVICE_NAME}] target keywords table unreadable for client {client_id} ({type(e).__name__})")
        return None
    return [{"keyword": r.get("keyword", ""), "target_position": r.get("target_position") or DEFAULT_TARGET_POSITION}
            for r in rows if (r.get("keyword") or "").strip()]


def approved_phrases(client_id: int) -> list:
    """The phrases the CLIENT approved, in the order approved: the agreed
    quarter goals' keywords, then the approved set of the keyword research.
    Never a suggestion, never a phrase an audit found or derived."""
    from core import organic_plan, quarter_goals
    out, seen = [], set()
    for name, source in (("quarter_goals", lambda: (quarter_goals.agreed(client_id) or {}).get("keywords") or []),
                         ("organic_plan", lambda: organic_plan.approved_keywords(client_id))):
        try:
            words = source()
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: approved phrases of {name} unreadable ({type(e).__name__})")
            words = []
        for word in words:
            key = normalize_keyword(word)
            if key and key not in seen:
                seen.add(key)
                out.append(" ".join(str(word).split()))
    return out


def get_target_keywords(client_id: int) -> dict:
    """{"available": bool, "source": "table" | "approved_phrases" | None,
    "keywords": [{"keyword", "target_position"}]}. The owner's table when it
    has rows; else the phrases the client approved; available=False = neither
    could give one (never an error)."""
    table = _table_keywords(client_id)
    if table:
        return {"available": True, "source": "table", "keywords": table}
    approved = approved_phrases(client_id)
    if approved:
        return {"available": True, "source": "approved_phrases", "keywords": [
            {"keyword": w, "target_position": DEFAULT_TARGET_POSITION} for w in approved]}
    return {"available": table is not None, "source": "table" if table is not None else None, "keywords": []}


def _check_soft_cap(client_id: int, count: int):
    if count <= TARGET_KEYWORDS_SOFT_CAP:
        return
    from core.chat_fallback import alert_once
    alert_once(SERVICE_NAME, client_id, "target_keywords_soft_cap",
               f"client {client_id}: {count} target keywords — above the internal soft cap of "
               f"{TARGET_KEYWORDS_SOFT_CAP}. Nothing was blocked; review the scope.",
               SOFT_CAP_ALERT_DAYS)


def _status(position, target, previous) -> str:
    if position is None:
        return "no_data"
    if position <= target:
        return "reached"
    if previous is not None and position < previous:
        return "improving"
    return "not_yet"


def organic_table(client_id: int) -> dict:
    """The organic section's whole data model. Never raises."""
    from datetime import date, timedelta
    targets = get_target_keywords(client_id)
    keywords = targets["keywords"]
    _check_soft_cap(client_id, len(keywords))

    connected = []
    for provider in PROVIDERS:
        try:
            if provider.id != "none" and provider.is_connected(client_id):
                connected.append(provider)
        except Exception as e:
            print(f"[{SERVICE_NAME}] {provider.id}.is_connected failed for client {client_id}: {e}")

    # The soft cap is deliberately absent from this dict — it never reaches a client
    base = {"keywords_available": targets["available"], "tracking_connected": bool(connected)}
    if not connected:
        base["rows"] = [{"keyword": k["keyword"], "target_position": k["target_position"],
                         "current_position": None, "change_30d": None, "status": "no_data",
                         "source": None, "position_kind": None} for k in keywords]
        base["summary"] = {"at_target": 0, "total": len(keywords)}
        return base

    words = [k["keyword"] for k in keywords]
    month_ago = (date.today() - timedelta(days=30)).isoformat()
    readings = {}
    for provider in connected:
        try:
            now = provider.get_positions(client_id, words)
            then = (provider.get_positions(client_id, words, as_of=month_ago)
                    if provider.capabilities.get("history") else {})
            readings[provider.id] = (provider, now, then)
        except Exception as e:
            print(f"[{SERVICE_NAME}] {provider.id}.get_positions failed for client {client_id}: {e}")

    # The site's REAL search terms, beside the target table and independent of it. AFTER the target read, so the
    # window's one read (and its record of what the target phrases matched) is the target table's. A read that failed leaves the
    # key out (the page then says nothing) - never an empty list in place of an unread one.
    for provider in connected:
        if hasattr(provider, "top_queries"):
            try:
                base["search_queries"] = provider.top_queries(client_id)
            except Exception as e:
                print(f"[{SERVICE_NAME}] {provider.id}.top_queries failed for client {client_id}: {type(e).__name__}")

    rows, at_target = [], 0
    for k in keywords:
        chosen = None
        for provider in connected:   # PROVIDERS order = best source first
            reading = readings.get(provider.id)
            if reading and (reading[1].get(k["keyword"]) or {}).get("position") is not None:
                chosen = reading
                break
        if not chosen:
            rows.append({"keyword": k["keyword"], "target_position": k["target_position"],
                         "current_position": None, "change_30d": None, "status": "no_data",
                         "source": None, "position_kind": None, "date": None})
            continue
        provider, now, then = chosen
        current = now[k["keyword"]]
        previous = (then.get(k["keyword"]) or {}).get("position")
        status = _status(current["position"], k["target_position"], previous)
        at_target += status == "reached"
        rows.append({
            "keyword": k["keyword"], "target_position": k["target_position"],
            "current_position": current["position"], "date": current.get("date"),
            # Positive = moved UP (a smaller position number)
            "change_30d": (round(previous - current["position"], 1) if previous is not None else None),
            "status": status, "source": provider.label_key,
            "position_kind": "exact" if provider.capabilities.get("exact_rank") else "average",
            # Only a source with clicks_impressions fills these (Search Console)
            "clicks": current.get("clicks"), "impressions": current.get("impressions"),
        })
    base["rows"] = rows
    base["summary"] = {"at_target": at_target, "total": len(keywords)}
    return base
