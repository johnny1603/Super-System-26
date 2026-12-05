"""A CONTROLLED COMPARISON of the three ways one phrase's results page is read, for the owner (2026-12-05).

Client 27's queued audit and the live check disagreed (the site at 2 in one, absent in the other; eight country
subdomains of one platform on a Hebrew first page). This reads the SAME phrase three ways within seconds - live
depth 10, queued depth 10, queued depth 100 - and stores every element the vendor returns with its type, both of
its rank fields, its host and its full address, so the three can be laid side by side.

`start` answers at once with a run id; the reads are background work (`work`), and each read stores how long it took.

Small and paid: at most MAX_PHRASES phrases, the listed cost is checked against CEILING_USD before anything is sent,
and the metered cost is checked again between calls. Started only by the owner with the typed word SPEND
(scripts/serp_compare.sh). It is no audit: nothing reaches a client, no stored audit is touched.
"""
import time
import uuid
from datetime import datetime, timezone

SERVICE_NAME = "serp_compare"
JOB_STALE_MINUTES = 15            # a run that says it is working for longer than this is no longer in flight
WORK_CALL_TIMEOUT_S = 600         # three live reads of up to dataforseo_connector.LIVE_TIMEOUT_SECONDS each, and the queue posts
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


class InFlight(ValueError):
    """A run of this client is still working: a second one is refused before anything is sent."""


def _job(run: dict) -> dict:
    return (run or {}).get("job") or {}


def in_flight(run: dict) -> bool:
    job = _job(run)
    if job.get("state") not in ("queued", "working"):
        return False
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(job.get("started_at"))).total_seconds()
    except (TypeError, ValueError):
        return False
    return age < JOB_STALE_MINUTES * 60


def _open_job(kind: str) -> dict:
    from core import seo_audit
    at = _now()
    return {"id": uuid.uuid4().hex[:12], "kind": kind, "state": "queued", "started_at": at, "started_at_israel": seo_audit.israel_time(at)}


def start(client_id: int, phrases: list, lang: str = "he", domain: str = "") -> dict:
    """OPEN a comparison and answer AT ONCE with its run id; the reads themselves are background work (`work`, in a
    request of its own), because three live reads can take minutes and the caller's connection does not wait that long
    (the run of 2026-12-04 finished and stored everything while its caller read "HTTP 000").
    Raises ValueError before anything is sent or stored when the list is empty, too long, its listed cost passes the
    ceiling, or a run of this client is still working."""
    from core import dataforseo_connector as dfs, seo_audit
    phrases = list(dict.fromkeys(str(p).strip() for p in phrases or [] if str(p).strip()))
    if not phrases or len(phrases) > MAX_PHRASES:
        raise ValueError(f"between 1 and {MAX_PHRASES} phrases")
    if listed_cost(len(phrases)) > CEILING_USD:
        raise ValueError("the listed cost passes the ceiling")
    if in_flight(_load(client_id)):
        raise InFlight("a comparison of this client is still working")
    job = _open_job("start")
    run = {"client_id": int(client_id), "domain": str(domain or "").strip().lower() or _domain(client_id), "language": lang,
           "started_at": job["started_at"], "started_at_israel": job["started_at_israel"], "listed_cost_usd": listed_cost(len(phrases)),
           "ceiling_usd": CEILING_USD, "job": job, "live_timeout_seconds": dfs.LIVE_TIMEOUT_SECONDS,
           "phrases": [{"phrase": p, **{name: {"state": "pending"} for name in READS}} for p in phrases],
           "sent": {name: {**{k: v for k, v in dfs._live_task("-", lang, 10).items() if k != "keyword"},
                           **({"method": "live"} if name == "live_10" else {"method": "queue", "priority": PRIORITY[name]})}
                    for name in READS}}
    _store(client_id, run)
    _hand_over(client_id, job["id"])
    return view(client_id)


def live_again(client_id: int) -> dict:
    """Send ONLY the live reads of the stored phrases again (real money: LISTED_USD["live_10"] a phrase), as
    background work like `start`. The queued reads are not sent again: the vendor keeps their answers, and
    `collect(again=True)` reads them free."""
    run = _load(client_id)
    if not run or len(run.get("phrases") or []) > MAX_PHRASES:
        raise ValueError("no stored comparison to read again")
    if in_flight(run):
        raise InFlight("a comparison of this client is still working")
    run["job"] = _open_job("live")
    _store(client_id, run)
    _hand_over(client_id, run["job"]["id"])
    return view(client_id)


def _read(run: dict, entry: dict, name: str, call, spent: float, again: bool = False) -> float:
    """ONE read, timed. How long it took is stored whether it answered or failed: a live read cut off by our own
    timeout shows that time beside its error."""
    from core import seo_audit
    at, clock = _now(), time.monotonic()
    try:
        got = call()
    except Exception as e:
        entry[name] = {"state": "error", "detail": f"{type(e).__name__}: {str(e)[:200]}", "at": at, "at_israel": seo_audit.israel_time(at),
                       "seconds": round(time.monotonic() - clock, 1)}
        return spent
    seconds = round(time.monotonic() - clock, 1)
    spent += got.get("cost") if isinstance(got.get("cost"), (int, float)) else LISTED_USD[name]
    entry[name] = {"at": at, "at_israel": seo_audit.israel_time(at), "cost": got.get("cost"), "seconds": seconds}
    if name == "live_10":
        # THE WHOLE ANSWER is kept beside what we read from it: a reading mistake never costs a second call
        entry[name].update(state="measured", meta=got.get("meta"), items=got.get("items"), raw=got.get("raw"),
                           **({"sent_again": True} if again else {}))
    else:
        entry[name].update(state="queued", id=got.get("id"))
    return spent


def work(client_id: int, run_id: str) -> dict:
    """The reads themselves, inside a request of their own. Taken once. The run is stored after EVERY read, so what
    came back is never lost to a request that ends early, and `view` shows the progress meanwhile."""
    from core import dataforseo_connector as dfs, seo_audit
    run = _load(client_id)
    job = _job(run)
    if job.get("id") != run_id or job.get("state") != "queued":
        return {"ran": False, "code": "not_this_run"}
    job["state"] = "working"
    _store(client_id, run)
    lang, spent = run.get("language") or "he", 0.0
    try:
        for entry in run["phrases"]:
            phrase = entry["phrase"]
            calls = ((("live_10", lambda p=phrase: dfs.compare_live(p, lang)),) if job["kind"] == "live" else
                     (("queue_10", lambda p=phrase: dfs.probe_queue(p, lang, 10, priority=1)),
                      ("queue_hi_10", lambda p=phrase: dfs.probe_queue(p, lang, 10, priority=2)),
                      ("live_10", lambda p=phrase: dfs.compare_live(p, lang))))
            for name, call in calls:
                if job["kind"] == "start" and spent + LISTED_USD[name] > CEILING_USD:
                    entry[name] = {"state": "not_sent", "detail": "ceiling", "at": _now()}
                else:
                    spent = _read(run, entry, name, call, spent, again=job["kind"] == "live")
                job["doing"] = f"{phrase}: {name} done"
                _store(client_id, run)
        state = "done"
    except Exception as e:                                # the store failing mid-run: say it, keep what there is
        state, job["error"] = "failed", f"{type(e).__name__}: {str(e)[:200]}"
        print(f"[{SERVICE_NAME}] client {client_id}: run {run_id} failed ({type(e).__name__})")
    at = _now()
    job.update(state=state, finished_at=at, finished_at_israel=seo_audit.israel_time(at))
    job.pop("doing", None)
    before = (run.get("metered_cost_usd") or 0) if job["kind"] == "live" else 0       # reading live again adds to the run's cost
    run["metered_cost_usd"] = round(before + spent, 5)
    _store(client_id, run)
    return {"ran": True, "state": state}


def _hand_over(client_id: int, run_id: str):
    """Give the reads a request of their own (the service calls itself); unreachable = they run on this thread. A test seam."""
    import os
    import threading

    def call():
        key = os.environ.get("ADMIN_KEY", "")
        if key:
            try:
                import httpx
                from core import agent_actions
                answer = httpx.post(f"{agent_actions._self_url()}/api/admin/serp-compare/{int(client_id)}/work",
                                    params={"run": run_id}, headers={"X-Admin-Key": key}, timeout=WORK_CALL_TIMEOUT_S)
                if answer.status_code == 200:
                    return
            except Exception as e:
                if type(e).__name__ in ("ReadTimeout", "RemoteProtocolError"):
                    return
        work(client_id, run_id)

    threading.Thread(target=call, name="serp-compare-work", daemon=True).start()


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
    out["in_flight"] = in_flight(run)
    job = _job(run)
    out["stale"] = job.get("state") in ("queued", "working") and not out["in_flight"]
    # HOW LONG EACH LIVE READ TOOK, against our own cut-off: what says whether the cut-off is enough
    took = [{"phrase": e.get("phrase"), "seconds": (e.get("live_10") or {}).get("seconds"), "state": (e.get("live_10") or {}).get("state")}
            for e in run.get("phrases") or [] if (e.get("live_10") or {}).get("seconds") is not None]
    out["live_read_seconds"] = {"reads": took, "longest": max([t["seconds"] for t in took] or [0]) if took else None,
                                "cut_off": run.get("live_timeout_seconds") or dfs.LIVE_TIMEOUT_SECONDS}
    return out
