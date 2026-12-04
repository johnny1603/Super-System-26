"""A CONTROLLED COMPARISON of the three ways one phrase's results page is read, for the owner (2026-12-05).

Client 27's queued audit and the live check disagreed (the site at 2 in one, absent in the other; eight country
subdomains of one platform on a Hebrew first page). This reads the SAME phrase three ways within seconds - live
depth 10, queued depth 10, queued depth 100 - and stores every element the vendor returns with its type, both of
its rank fields, its host and its full address, so the three can be laid side by side.

Small and paid: at most MAX_PHRASES phrases, the listed cost is checked against CEILING_USD before anything is sent,
and the metered cost is checked again between calls. Started only by the owner with the typed word SPEND
(scripts/serp_compare.sh). It is no audit: nothing reaches a client, no stored audit is touched.
"""
from datetime import datetime, timezone

SERVICE_NAME = "serp_compare"
PREFIX = "serp_compare:"
MAX_PHRASES = 3
CEILING_USD = 0.20
# The vendor's pricing page, read 2026-12-05: one results page of ten is $0.002 live and $0.0006 in the standard
# queue; a deeper read is billed per ten results. Used ONLY to say the cost beforehand; the money is metered from
# each answer's own cost.
LISTED_USD = {"live_10": 0.002, "queue_10": 0.0006, "queue_100": 0.006}
READS = ("live_10", "queue_10", "queue_100")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def listed_cost(phrases: int) -> float:
    return round(phrases * sum(LISTED_USD.values()), 4)


def _db():
    from core import seo_audit
    return seo_audit._db()


def _store(client_id: int, run: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": run, "updated_at": _now()},
                                       on_conflict="key").execute()


def _load(client_id: int) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or []
    return rows[0]["value"] if rows and isinstance(rows[0].get("value"), dict) else {}


def _domain(client_id: int) -> str:
    from core import seo_audit
    return str(((seo_audit.stored(client_id) or {}).get("latest") or {}).get("domain") or "")


def start(client_id: int, phrases: list, lang: str = "he", domain: str = "") -> dict:
    """Send the three reads of every phrase, one after the other. Raises ValueError before anything is sent when the
    list is empty, too long, or its listed cost passes the ceiling."""
    from core import dataforseo_connector as dfs, seo_audit
    phrases = list(dict.fromkeys(str(p).strip() for p in phrases or [] if str(p).strip()))
    if not phrases or len(phrases) > MAX_PHRASES:
        raise ValueError(f"between 1 and {MAX_PHRASES} phrases")
    if listed_cost(len(phrases)) > CEILING_USD:
        raise ValueError("the listed cost passes the ceiling")
    started = _now()
    run = {"client_id": int(client_id), "domain": str(domain or "").strip().lower() or _domain(client_id), "language": lang,
           "started_at": started, "started_at_israel": seo_audit.israel_time(started), "listed_cost_usd": listed_cost(len(phrases)),
           "ceiling_usd": CEILING_USD, "phrases": [],
           "sent": {name: {k: v for k, v in dfs._task("serp", keyword="-", language=lang, depth=100 if name == "queue_100" else 10).items()
                           if k != "keyword"} for name in READS}}
    spent = 0.0
    for phrase in phrases:
        entry = {"phrase": phrase}
        calls = (("queue_100", lambda p=phrase: dfs.probe_queue(p, lang, 100)), ("queue_10", lambda p=phrase: dfs.probe_queue(p, lang, 10)),
                 ("live_10", lambda p=phrase: dfs.compare_live(p, lang)))
        for name, call in calls:
            at = _now()
            if spent + LISTED_USD[name] > CEILING_USD:
                entry[name] = {"state": "not_sent", "detail": "ceiling", "at": at}
                continue
            try:
                got = call()
            except Exception as e:
                entry[name] = {"state": "error", "detail": f"{type(e).__name__}: {str(e)[:200]}", "at": at}
                continue
            spent += got.get("cost") if isinstance(got.get("cost"), (int, float)) else LISTED_USD[name]
            entry[name] = {"at": at, "at_israel": seo_audit.israel_time(at), "cost": got.get("cost")}
            if name == "live_10":
                entry[name].update(state="measured", meta=got.get("meta"), items=got.get("items"))
            else:
                entry[name].update(state="queued", id=got.get("id"))
        run["phrases"].append(entry)
    run["metered_cost_usd"] = round(spent, 5)
    _store(client_id, run)
    return view(client_id, run)


def collect(client_id: int) -> dict:
    """One free look at every queued read that is not in yet."""
    from core import dataforseo_connector as dfs, seo_audit
    run = _load(client_id)
    if not run:
        return {}
    for entry in run.get("phrases") or []:
        for name in ("queue_10", "queue_100"):
            read = entry.get(name) or {}
            if read.get("state") != "queued" or not read.get("id"):
                continue
            at = _now()
            try:
                got = dfs.compare_collect(read["id"])
            except Exception as e:
                read["last"] = {"at": at, "said": f"{type(e).__name__}: {str(e)[:200]}"}
                continue
            if got.get("ready"):
                read.update(state="measured", collected_at=at, collected_at_israel=seo_audit.israel_time(at),
                            meta=got.get("meta"), items=got.get("items"))
            else:
                read["last"] = {"at": at, "said": f'{got.get("code")}: {got.get("said")}', "waiting": bool(got.get("waiting"))}
    _store(client_id, run)
    return view(client_id, run)


def view(client_id: int, run: dict = None) -> dict:
    """The stored comparison, with where the client stands in each read - by THE SAME matcher the audit uses
    (`seo_audit.locate`), against every host of the client."""
    from core import seo_audit, seo_method
    run = run if run is not None else _load(client_id)
    if not run:
        return {}
    domain = run.get("domain") or ""
    seen = sorted({i.get("domain") for e in run.get("phrases") or [] for name in READS for i in (e.get(name) or {}).get("items") or []
                   if i.get("domain")})
    try:
        hosts = seo_method.read_hosts(domain, seo_method._known_hosts(client_id), [], seo_method.same_name(domain, seen)) if domain else {}
    except Exception as e:
        hosts = {"main": domain, "own": [domain], "rows": [], "detail": type(e).__name__}
    out = dict(run, hosts=hosts, position_means="position among the organic results (the vendor's rank_group); "
                                                "`absolute` is the place among all elements of the page (rank_absolute)")
    out["phrases"] = [{**entry, **{name: ({**entry[name], "client": seo_audit.locate(entry[name].get("items"), domain, hosts)}
                                         if (entry.get(name) or {}).get("state") == "measured" else entry.get(name)) for name in READS}}
                      for entry in run.get("phrases") or []]
    out["waiting"] = sum(1 for e in run.get("phrases") or [] for name in READS if (e.get(name) or {}).get("state") == "queued")
    return out
