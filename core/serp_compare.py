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
# Since 2026-12-05 every read sends resolve_poisoned_results, which by the vendor's documentation adds "the price of
# one SERP page" to the task: each figure below is the read's own price plus one page of ten at the same rate (our
# reading of that sentence; the money is metered from the vendor's own `cost`, whatever it turns out to be).
LISTED_USD = {"live_10": 0.004, "queue_10": 0.0012, "queue_hi_10": 0.0024, "queue_100": 0.0066}
# What a run sends (the owner, 2026-12-05): live, the standard queue and the HIGH-PRIORITY queue, all ten deep, so he
# can decide how audits read positions. A run stored before that also holds a queued read 100 deep.
READS = ("live_10", "queue_10", "queue_hi_10")
ALL_READS = READS + ("queue_100",)
PRIORITY = {"queue_10": 1, "queue_hi_10": 2}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def listed_cost(phrases: int) -> float:
    return round(phrases * sum(LISTED_USD[name] for name in READS), 4)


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
           "sent": {name: {**{k: v for k, v in dfs._live_task("-", lang, 10).items() if k != "keyword"},
                           **({"method": "live"} if name == "live_10" else {"method": "queue", "priority": PRIORITY[name]})}
                    for name in READS}}
    spent = 0.0
    for phrase in phrases:
        entry = {"phrase": phrase}
        calls = (("queue_10", lambda p=phrase: dfs.probe_queue(p, lang, 10, priority=1)),
                 ("queue_hi_10", lambda p=phrase: dfs.probe_queue(p, lang, 10, priority=2)),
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
                # THE WHOLE ANSWER is kept beside what we read from it: a reading mistake never costs a second call
                entry[name].update(state="measured", meta=got.get("meta"), items=got.get("items"), raw=got.get("raw"))
            else:
                entry[name].update(state="queued", id=got.get("id"))
        run["phrases"].append(entry)
    run["metered_cost_usd"] = round(spent, 5)
    _store(client_id, run)
    return view(client_id, run)


def reparse(client_id: int) -> dict:
    """Read the STORED whole answers again with today's reader. No call at all."""
    from core import dataforseo_connector as dfs
    run = _load(client_id)
    if not run:
        return {}
    for entry in run.get("phrases") or []:
        for name in ALL_READS:
            read = entry.get(name) or {}
            if isinstance(read.get("raw"), dict):
                read.update(dfs.full_items(read["raw"]), reparsed_at=_now())
    _store(client_id, run)
    return view(client_id, run)


def live_again(client_id: int) -> dict:
    """Send ONLY the live reads of the stored phrases again (real money: LISTED_USD["live_10"] a phrase). The queued
    reads are not sent again: the vendor keeps their answers, and `collect(again=True)` reads them free."""
    from core import dataforseo_connector as dfs, seo_audit
    run = _load(client_id)
    if not run or len(run.get("phrases") or []) > MAX_PHRASES:
        raise ValueError("no stored comparison to read again")
    spent = 0.0
    for entry in run["phrases"]:
        at = _now()
        try:
            got = dfs.compare_live(entry["phrase"], run.get("language") or "he")
        except Exception as e:
            entry["live_10"] = {"state": "error", "detail": f"{type(e).__name__}: {str(e)[:200]}", "at": at}
            continue
        spent += got.get("cost") if isinstance(got.get("cost"), (int, float)) else LISTED_USD["live_10"]
        entry["live_10"] = {"state": "measured", "at": at, "at_israel": seo_audit.israel_time(at), "cost": got.get("cost"),
                            "meta": got.get("meta"), "items": got.get("items"), "raw": got.get("raw"), "sent_again": True}
    run["metered_cost_usd"] = round((run.get("metered_cost_usd") or 0) + spent, 5)
    _store(client_id, run)
    return view(client_id, run)


def collect(client_id: int, again: bool = False) -> dict:
    """One free look at every queued read that is not in yet. With `again`, every queued read is fetched anew from
    the vendor by its task id (still free) - what recovers a run whose answers were read wrongly."""
    from core import dataforseo_connector as dfs, seo_audit
    run = _load(client_id)
    if not run:
        return {}
    for entry in run.get("phrases") or []:
        for name in ("queue_10", "queue_hi_10", "queue_100"):
            read = entry.get(name) or {}
            if not read.get("id") or (read.get("state") != "queued" and not (again and read.get("state") == "measured")):
                continue
            at = _now()
            try:
                got = dfs.compare_collect(read["id"])
            except Exception as e:
                read["last"] = {"at": at, "said": f"{type(e).__name__}: {str(e)[:200]}"}
                continue
            if got.get("ready"):
                read.update(state="measured", collected_at=at, collected_at_israel=seo_audit.israel_time(at),
                            meta=got.get("meta"), items=got.get("items"), raw=got.get("raw"))
            else:
                read["last"] = {"at": at, "said": f'{got.get("code")}: {got.get("said")}', "waiting": bool(got.get("waiting"))}
    _store(client_id, run)
    return view(client_id, run)


def view(client_id: int, run: dict = None) -> dict:
    """The stored comparison, with where the client stands in each read - by THE SAME matcher the audit uses
    (`seo_audit.locate`), against every host of the client."""
    from core import dataforseo_connector as dfs, seo_audit, seo_method
    run = run if run is not None else _load(client_id)
    if not run:
        return {}
    domain = run.get("domain") or ""
    seen = sorted({i.get("domain") for e in run.get("phrases") or [] for name in ALL_READS for i in (e.get(name) or {}).get("items") or []
                   if i.get("domain")})
    try:
        hosts = seo_method.client_hosts(client_id, domain, [], seen) if domain else {}
    except Exception as e:
        hosts = {"main": domain, "own": [domain], "rows": [], "detail": type(e).__name__}
    out = dict(run, hosts=hosts, position_means="position among the organic results (the vendor's rank_group); "
                                                "`absolute` is the place among all elements of the page (rank_absolute)")
    def shown(read: dict, phrase: str, name: str = "") -> dict:
        # the whole answer stays in the store; the view says only that it is there
        raw = (read or {}).get("raw")
        read = {**{k: v for k, v in (read or {}).items() if k != "raw"}, "raw_stored": isinstance(raw, dict)}
        # THE VENDOR'S OWN TASK ID of the read, to hand to its support: a queued read's is the posted task's, a live
        # read's is in its answer
        first = ((raw.get("tasks") or [{}])[0] if isinstance(raw, dict) else {}) or {}
        read["task_id"] = read.get("id") or first.get("id") or ""
        if read.get("state") == "measured":
            items = read.get("items") or []
            read["client"] = seo_audit.locate(items, domain, hosts)
            read["suspect"] = seo_audit.suspect_reason(items, phrase)          # the same plausibility check the audit runs
            organic = [i for i in items if i.get("type") == "organic"]
            # how many organic results the vendor marked as RESTORED from a poisoned page (`from_web` in `checks`)
            read["restored"] = {"organic": len(organic), "from_web": sum(1 for i in organic if i.get("from_web")),
                                "checks_reported": sum(1 for i in organic if "checks" in i),
                                # asked = the request of this read carried the parameter: the vendor's echo of the
                                # task when the answer holds one, else what the run recorded it sent
                                "asked": bool((first.get("data") or {}).get(dfs.RESOLVE_POISONED)
                                              or ((run.get("sent") or {}).get(name) or {}).get(dfs.RESOLVE_POISONED))}
            read["addresses"] = {"elements": len(items), "with_host": sum(1 for i in items if i.get("domain")),
                                 "organic": sum(1 for i in items if i.get("type") == "organic"),
                                 "organic_with_host": sum(1 for i in items if i.get("type") == "organic" and i.get("domain")),
                                 "organic_link_still_wrapped": sum(1 for i in items if i.get("type") == "organic"
                                                                   and (i.get("unresolved") or i.get("host_from")))}
        return read
    out["phrases"] = [{**entry, **{name: shown(entry.get(name), entry.get("phrase") or "", name) for name in ALL_READS if name in entry}} for entry in run.get("phrases") or []]
    out["waiting"] = sum(1 for e in run.get("phrases") or [] for name in ALL_READS if (e.get(name) or {}).get("state") == "queued")
    return out
