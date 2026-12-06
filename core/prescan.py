"""The pre-scan: we LOOK before we ASK (2026-12-06, the owner's rule for the deep characterization).

Client 27's run-through: the manager asked the client things the system could have read itself. From now on,
before the manager asks anything, the system reads what it already has access to for that client and the manager
opens by saying what he found. Reading is inside what the client bought: it is done, never asked for.

WHAT IS READ, and from where (each source apart; one that fails or is not connected is left out and logged,
never guessed, never shown as zero):

  store        agents/store_agent.sales_summary   orders, revenue, average order, top products - 30 and 90 days
  products     the store's catalogue, read only   how many products, the categories, the price range
  site         the connected site                 its pages (titles), how many posts, the homepage's own title
  search       Search Console, the chosen property  the queries people found the site by, 28 days, Israel
  traffic      Analytics, the chosen property     core/site_traffic (the same reader the Performance page uses)
  advertising  the advertising accounts           what was spent in the last 30 days
  connections  core/client_journey                what is connected
  brand        core/brand_package (file ids only)  whether a logo file is on file
  market       core/competitor_research (website lens) - a web search, allowed before the interview

NEVER here: core/dataforseo_connector or any other paid vendor read. Those start after the interview.

WHAT A FINDING IS: an OBSERVATION of ours. It is never stored as the owner's words and never treated as one.
It becomes a characterization field only when the client confirms it in the conversation
(agents/interview_agent.confirmed_words) - and what the owner states himself always wins over it.

Storage: ONE app_settings row per client, `prescan:<client_id>` = {"at", "sources": {...}, "failed": [...]}.
No migration. Cleared with the client (core/client_deletion reads the app_settings prefixes) and by a
characterization reset (core/intake_reset), so the scan and the opening run again.
"""
import re
import threading
from datetime import date, datetime, timedelta, timezone

SERVICE_NAME = "prescan"
PREFIX = "prescan:"
MAX_AGE_HOURS = 24                   # a scan older than this is read again before it is spoken from
SOURCE_SECONDS = 25                  # one source's bound inside a client's request
MARKET_SECONDS = 120                 # the web search, which only ever runs behind the page
SEARCH_DAYS = 28
SEARCH_LAG_DAYS = 3                  # Search Console's final data trails by about three days
TOP_QUERIES = 12
TOP_PRODUCTS = 5
TOP_CATEGORIES = 8
PAGES_SHOWN = 25
QUICK = ("store", "products", "site", "search", "traffic", "advertising", "connections", "brand")
SLOW = ("market",)
# Numbers a sentence may always carry: small counts, the periods we speak in, and percentages' ends
PLAIN_NUMBERS = {str(n) for n in range(0, 13)} | {"14", "24", "28", "30", "60", "90", "100"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ─── Doors (each one is replaced in the tests) ───────────────────────────────

def _db():
    from agents.client_agent import _db as db
    return db()


def _read(client_id: int) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": value,
                                        "updated_at": _now().isoformat()}, on_conflict="key").execute()


def _delete(client_id: int):
    _db().table("app_settings").delete().eq("key", f"{PREFIX}{int(client_id)}").execute()


def _store_summary(client_id: int, period: str) -> dict:
    from agents import store_agent
    return store_agent.sales_summary(client_id, period)


def _store_measured(client_id: int) -> dict:
    from agents import store_agent
    return store_agent.measured(client_id, "last_30_days")


def _store_products(client_id: int) -> list:
    """The published catalogue, read only: name, price, categories. [] when no store is connected."""
    from agents import store_agent
    from core import woocommerce_service as wc
    creds = store_agent.credentials(client_id)
    if not creds:
        return []
    listing = wc.get_all(creds["site"], wc.API_PREFIX + "products", creds["auth"],
                         {"status": "publish", "_fields": "id,name,price,categories"})
    return listing.get("items") or []


def _site_connection(client_id: int) -> tuple:
    from agents import website_agent
    return website_agent._creds(website_agent._get_connection(client_id))


def _site_content(site: str, user: str, password: str, kind: str, limit: int) -> list:
    from core import wordpress_service
    return wordpress_service.list_content(site, user, password, kind, limit)


def _site_public(site: str) -> dict:
    from core import wordpress_service
    return wordpress_service.public_page_summary(site)


def _search_rows(client_id: int) -> dict:
    """{"property", "rows"} from the client's chosen Search Console property, or {} (flag off / not connected)."""
    from core import rank_tracking, search_console_service
    from core.round2_flags import search_console_enabled
    if not search_console_enabled():
        return {}
    provider = next(p for p in rank_tracking.PROVIDERS if p.id == "search_console")
    conn = provider._connection(client_id)
    if not (conn.get("access_token") and conn.get("account_id")):
        return {}
    end = date.today() - timedelta(days=SEARCH_LAG_DAYS)
    start = end - timedelta(days=SEARCH_DAYS - 1)
    rows = search_console_service.query_by_keyword(conn["access_token"], conn["account_id"], start.isoformat(), end.isoformat())
    return {"property": conn["account_id"], "rows": rows, "from": start.isoformat(), "to": end.isoformat()}


def _traffic(client_id: int) -> dict:
    from core import site_traffic
    return site_traffic.for_agent(site_traffic.traffic(client_id))


def _ad_spend(client_id: int) -> dict:
    from agents.budget_agent import get_ad_spend
    return get_ad_spend(client_id)


def _connections(client_id: int) -> dict:
    from core import client_journey
    return client_journey.connection_status(client_id)


def _logo_files(client_id: int) -> dict:
    from core import brand_package
    return brand_package._logo_files(client_id)


def _market_research(client_id: int) -> dict:
    from core import competitor_research
    return competitor_research.research(client_id, "website")


# ─── The sources ─────────────────────────────────────────────────────────────

def _text(value, limit: int) -> str:
    if isinstance(value, dict):
        value = value.get("rendered") or ""
    return re.sub(r"<[^>]+>", "", " ".join(str(value or "").split()))[:limit]


def _period(summary: dict) -> dict:
    top = [str(p.get("name") or "")[:80] for p in (summary.get("top_products") or [])[:TOP_PRODUCTS] if p.get("name")]
    return {"paid_orders": summary.get("paid_orders"), "net_revenue": summary.get("net_revenue"),
            "average_order_value": summary.get("average_order_value") or None, "currency": summary.get("currency") or "",
            "top_products": top, "complete": bool(summary.get("complete", True))}


def read_store(client_id: int) -> dict:
    month = _store_summary(client_id, "last_30_days") or {}
    if not month.get("connected"):
        measured = _store_measured(client_id) or {}
        return {"connected": False, "measured_without_login": measured} if measured.get("available") else {}
    quarter = _store_summary(client_id, "last_90_days") or {}
    out = {"connected": True, "last_30_days": _period(month)}
    if quarter.get("connected"):
        out["last_90_days"] = _period(quarter)
    return out


def read_products(client_id: int) -> dict:
    items = _store_products(client_id)
    if not items:
        return {}
    prices, categories = [], {}
    for item in items:
        try:
            price = float(item.get("price") or 0)
        except (TypeError, ValueError):
            price = 0
        if price > 0:
            prices.append(price)
        for category in item.get("categories") or []:
            name = _text(category.get("name"), 60)
            if name and name.lower() != "uncategorized":
                categories[name] = categories.get(name, 0) + 1
    out = {"count": len(items), "examples": [_text(i.get("name"), 80) for i in items[:TOP_PRODUCTS] if i.get("name")],
           "categories": [name for name, _ in sorted(categories.items(), key=lambda kv: -kv[1])[:TOP_CATEGORIES]]}
    if prices:
        prices.sort()
        out.update(price_low=round(prices[0], 2), price_high=round(prices[-1], 2), price_middle=round(prices[len(prices) // 2], 2))
    return out


def read_site(client_id: int) -> dict:
    site, user, password = _site_connection(client_id)
    if not site:
        return {}
    out = {"address": site}
    try:
        public = _site_public(site) or {}
        if public.get("available"):
            out["homepage"] = {"title": _text(public.get("title"), 140), "description": _text(public.get("description"), 300),
                               "headings": [_text(h, 100) for h in (public.get("headings") or [])[:8]]}
            if public.get("social_links"):
                # which networks the site itself links to - never a follower count: we cannot read those
                out["links_to_social"] = list(public["social_links"])[:6]
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: homepage not read ({type(e).__name__})")
    if user and password:
        pages = _site_content(site, user, password, "page", 50) or []
        posts = _site_content(site, user, password, "post", 50) or []
        out["pages"] = [_text(p.get("title"), 90) for p in pages if p.get("status") == "publish"][:PAGES_SHOWN]
        out["published_posts"] = sum(1 for p in posts if p.get("status") == "publish")
    return out if len(out) > 1 else {}


def read_search(client_id: int) -> dict:
    got = _search_rows(client_id)
    if not got:
        return {}
    rows = sorted(got.get("rows") or [], key=lambda r: (-(r.get("clicks") or 0), -(r.get("impressions") or 0)))
    return {"property": got.get("property"), "from": got.get("from"), "to": got.get("to"), "country": "Israel",
            "queries_found": len(rows),
            "top_queries": [{"query": str(r.get("query") or "")[:80], "clicks": int(r.get("clicks") or 0),
                             "impressions": int(r.get("impressions") or 0),
                             "average_position": round(float(r["position"]), 1) if r.get("position") is not None else None}
                            for r in rows[:TOP_QUERIES]]}


def read_traffic(client_id: int) -> dict:
    got = _traffic(client_id) or {}
    return got if got.get("available") else {}


def read_advertising(client_id: int) -> dict:
    spend = _ad_spend(client_id) or {}
    platforms = {name: block for name, block in (("google", spend.get("google_ads") or {}), ("meta", spend.get("meta_ads") or {}))
                 if block.get("connected") and not block.get("error") and not block.get("needs_reconnect")}
    if not platforms:
        return {}
    return {"period": "last_30_days", "spent": round(float(spend.get("total_ils") or 0), 2), "accounts_read": sorted(platforms)}


def read_brand(client_id: int) -> dict:
    return {"logo_on_file": bool(_logo_files(client_id) or {})}


def read_connections(client_id: int) -> dict:
    status = _connections(client_id) or {}
    return {"connected": list(status.get("connected") or []), "missing": list(status.get("missing") or [])}


def read_market(client_id: int) -> dict:
    got = _market_research(client_id) or {}
    if not got.get("success") or not got.get("summary"):
        return {}
    return {"summary": _text(got["summary"], 1500), "researched_on": str(got.get("researched_at") or _now().isoformat())[:10],
            "how": "a web search of ours, not the client's words"}


READERS = {"store": read_store, "products": read_products, "site": read_site, "search": read_search, "traffic": read_traffic,
           "advertising": read_advertising, "connections": read_connections, "brand": read_brand, "market": read_market}


# ─── The scan ────────────────────────────────────────────────────────────────

def _gather(client_id: int, names: tuple, seconds: int) -> tuple:
    """Each source in its own thread, bounded. ({name: data}, [names that failed])."""
    got, failed, threads = {}, [], []

    def one(name):
        try:
            data = READERS[name](client_id)
            if data:
                got[name] = data
        except Exception as e:
            failed.append(name)
            print(f"[{SERVICE_NAME}] client {client_id}: {name} not read ({type(e).__name__}: {str(e)[:160]})")

    for name in names:
        thread = threading.Thread(target=one, args=(name,), name=f"prescan-{name}", daemon=True)
        thread.start()
        threads.append((name, thread))
    deadline = _now() + timedelta(seconds=seconds)
    for name, thread in threads:
        thread.join(max(0.0, (deadline - _now()).total_seconds()))
        if thread.is_alive() and name not in failed:
            failed.append(name)
            print(f"[{SERVICE_NAME}] client {client_id}: {name} not read (slower than {seconds}s)")
    return dict(got), sorted(set(failed))


def run(client_id: int, quick: bool = True) -> dict:
    """Read every quick source now (and the web search too when `quick` is False) and store the scan.
    Never raises: a scan that could not be stored is still returned."""
    client_id = int(client_id)
    sources, failed = _gather(client_id, QUICK, SOURCE_SECONDS)
    if not quick:
        slow, slow_failed = _gather(client_id, SLOW, MARKET_SECONDS)
        sources.update(slow)
        failed = sorted(set(failed) | set(slow_failed))
    else:
        try:
            kept = (_read(client_id).get("sources") or {})
            for name in SLOW:                      # a quick re-read never throws the web search away
                if kept.get(name):
                    sources[name] = kept[name]
        except Exception:
            pass
    scan = {"at": _now().isoformat(), "sources": sources, "failed": failed, "full": not quick or all(n in sources for n in SLOW)}
    try:
        _write(client_id, scan)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the scan was not stored ({type(e).__name__})")
    print(f"[{SERVICE_NAME}] client {client_id}: scanned ({', '.join(sorted(sources)) or 'nothing readable'}"
          f"{'; not read: ' + ', '.join(failed) if failed else ''})")
    return scan


def stored(client_id: int) -> dict:
    """The stored scan, or {} (none, or unreadable). Never raises."""
    try:
        return _read(int(client_id))
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the stored scan was not read ({type(e).__name__})")
        return {}


def fresh(scan: dict, hours: int = MAX_AGE_HOURS) -> bool:
    try:
        return datetime.fromisoformat(str(scan.get("at")).replace("Z", "+00:00")) > _now() - timedelta(hours=hours)
    except Exception:
        return False


def get(client_id: int) -> dict:
    """The scan the manager speaks from: the stored one while it is fresh, else a quick read now."""
    scan = stored(client_id)
    return scan if scan and fresh(scan) else run(client_id, quick=True)


_running = set()
_lock = threading.Lock()


def start(client_id: int) -> bool:
    """Start a FULL scan behind the page (the connections are ready, nobody asked). One at a time per
    client; nothing starts while a fresh full scan is on record. True when one was started."""
    client_id = int(client_id)
    scan = stored(client_id)
    if scan and fresh(scan) and scan.get("full"):
        return False
    with _lock:
        if client_id in _running:
            return False
        _running.add(client_id)

    def work():
        try:
            run(client_id, quick=False)
        finally:
            with _lock:
                _running.discard(client_id)

    threading.Thread(target=work, name="prescan", daemon=True).start()
    return True


def forget(client_id: int) -> bool:
    """The stored scan is removed (a characterization run again starts by looking again)."""
    try:
        _delete(int(client_id))
        return True
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the scan was not removed ({type(e).__name__})")
        return False


# ─── What the manager is given, and the check on what he says ────────────────

RULE = ("`found` is what WE read from this client's own store, site, Google data and accounts before this conversation "
        "(`found.scanned_at`). It is an OBSERVATION of ours, never the owner's words. Say only what stands in it, with its "
        "own numbers and its own period; a source that is absent was not read - do not mention it and never guess it. "
        "`found.market` is a web search of ours: background for you, never quoted to the client as a fact about them.")


def for_prompt(scan: dict) -> dict:
    """The scan as the manager's data: the sources as they are, when they were read, and the rule."""
    sources = (scan or {}).get("sources") or {}
    if not sources:
        return {}
    return {"scanned_at": str((scan or {}).get("at") or "")[:16], **sources, "rule": RULE}


_NUMBER = re.compile(r"\d[\d,.]*\d|\d")


def _forms(value) -> set:
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return set()
    out = {f"{number:g}", f"{number:.1f}".rstrip("0").rstrip("."), str(int(round(number)))}
    return {text for text in out if text}


def numbers(value) -> set:
    """Every number that stands in the scan, in the forms a sentence may write it."""
    out = set()
    if isinstance(value, dict):
        for item in value.values():
            out |= numbers(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            out |= numbers(item)
    elif isinstance(value, bool) or value is None:
        pass
    elif isinstance(value, (int, float)):
        out |= _forms(value)
    else:
        for found in _NUMBER.findall(str(value)):
            out |= _forms(found.rstrip(".,"))
    return out


def unsupported_numbers(text: str, scan: dict, also=None) -> list:
    """The numbers in `text` that stand nowhere in the scan (nor in `also`: what the client's file holds).
    [] = every number the sentence carries was really read."""
    allowed = numbers((scan or {}).get("sources") or {}) | numbers(also) | PLAIN_NUMBERS
    out = []
    for found in _NUMBER.findall(str(text or "")):
        forms = _forms(found.rstrip(".,"))
        if forms and not (forms & allowed):
            out.append(found)
    return out
