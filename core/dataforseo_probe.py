"""The owner's step-by-step check of DataForSEO before it is switched on for
anyone (2026-12-03, docs/DATAFORSEO.md). Admin only; run with
scripts/dataforseo_probe.sh.

The order is the owner's:
  free     the two unbilled reads — Israel/Hebrew coverage of the Labs
           database, and the account balance;
  sandbox  one call per endpoint against the vendor's free sandbox (DUMMY
           data): proves the request and the parsing, spends nothing;
  live     ONE real call per endpoint: did it work, what it cost by the
           response's own cost field, what came back for an Israeli Hebrew
           query. A refusal is kept in the vendor's exact words.

Every result is stored (app_settings `dataforseo_probe`) with its date and is
HISTORY when read back. The audit estimate multiplies MEASURED live costs by
`AUDIT_CALLS`; an endpoint that was not measured makes it "not measured",
never a guess. No client is involved and the client-work switch
(`dataforseo_enabled`) is not touched here.
"""
from datetime import datetime, timezone

SERVICE_NAME = "dataforseo_probe"
STORE_KEY = "dataforseo_probe"
ENDPOINTS = ("serp", "onpage", "labs", "backlinks")
KINDS = {"serp": "serp", "onpage": "onpage", "labs": "ranked_keywords", "backlinks": "summary"}
MODES = ("free", "sandbox", "live", "queue", "collect")
SAMPLE_ROWS = 5
# OUR ASSUMPTION of what one full SEO audit for one client asks (not a vendor figure): 20 phrases' live positions,
# 10 pages crawled, the ranked phrases of the client and three competitors, the backlink totals of the same four.
SERP_DEPTH = 100       # the results call is probed as deep as the audit reads (seo_audit.POSITION_DEPTH; a test holds them equal)
AUDIT_CALLS = {"serp": 20, "onpage": 10, "labs": 4, "backlinks": 4}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stored() -> dict:
    from core import dataforseo_budget
    try:
        return dataforseo_budget._read(STORE_KEY)
    except Exception as e:
        print(f"[{SERVICE_NAME}] stored results unreadable ({type(e).__name__})")
        return {}


def _keep(name: str, result: dict):
    from core import dataforseo_budget
    try:
        value = _stored()
        value[name] = result
        dataforseo_budget._write(STORE_KEY, value)
    except Exception as e:
        print(f"[{SERVICE_NAME}] result not stored ({type(e).__name__})")


def _attempt(name: str, mode: str, call) -> dict:
    """Run one call and say exactly what happened: ok / not_sent (our ceiling)
    / refused (the vendor's code and words) / disabled (no login) / error."""
    from core import dataforseo_budget, dataforseo_connector as dfs
    out = {"step": name, "mode": mode, "at": _now(), "ok": False}
    try:
        out.update(call(), ok=True, outcome="ok")
    except dataforseo_budget.NotSent as e:
        out.update(outcome="not_sent", reason=e.reason, detail=str(e))
    except dfs.Refused as e:
        out.update(outcome="refused", vendor_code=e.code, vendor_said=e.said, http=e.http)
    except dfs.Disabled as e:
        out.update(outcome="disabled", detail=str(e))
    except Exception as e:
        out.update(outcome="error", detail=f"{type(e).__name__}: {str(e)[:200]}")
    _keep(f"{name}:{mode}", out)
    return out


def _sample(data):
    if isinstance(data, list):
        return data[:SAMPLE_ROWS]
    if isinstance(data, dict) and isinstance(data.get("checks"), dict):
        return {**data, "checks": {k: v for k, v in list(data["checks"].items())[:12]}}
    return data


def free() -> dict:
    """The two unbilled reads. The coverage number is the first thing the owner asked for."""
    from core import dataforseo_budget, dataforseo_connector as dfs

    def coverage():
        got = dfs.coverage()
        hebrew = next((lang for lang in got.get("languages") or [] if lang.get("code") == "he"), None)
        return {"israel_found": got.get("found"), "location": got.get("location"), "hebrew": hebrew,
                "languages": got.get("languages")}

    def balance():
        got = dfs.balance()
        dataforseo_budget.note_balance(got.get("balance"))
        return got
    return {"coverage": _attempt("coverage", "free", coverage), "balance": _attempt("balance", "free", balance)}


def endpoints(mode: str, keyword: str, domain: str, url: str = "") -> dict:
    """One call per endpoint on the sandbox (dummy data, free) or live (real money)."""
    from core import dataforseo_connector as dfs
    if mode not in ("sandbox", "live"):
        raise ValueError(mode)
    keyword, domain = str(keyword or "").strip(), str(domain or "").strip().lower()
    url = str(url or "").strip() or (f"https://{domain}/" if domain else "")
    if not keyword or not domain:
        raise ValueError("a keyword and a domain are required")
    params = {"serp": {"keyword": keyword, "language": "he", "depth": SERP_DEPTH}, "onpage": {"url": url},
              "labs": {"domain": domain, "language": "he", "limit": 10}, "backlinks": {"domain": domain}}
    out = {}
    for name in ENDPOINTS:
        def call(name=name):
            got = dfs.probe_call(KINDS[name], mode, **params[name])
            out = {"asked": params[name], "cost_usd": got["cost"], "items": got["items"], "sample": _sample(got["data"]),
                   "dummy_data": mode == "sandbox", "seconds": got.get("seconds")}
            if name == "serp":
                out["rows_without_address"] = _blind(got["data"])     # Google's redirect links a live call leaves wrapped
            return out
        out[name] = _attempt(name, mode, call)
    return out


def _blind(rows) -> int:
    return sum(1 for r in rows or [] if isinstance(r, dict) and r.get("unresolved"))


def queue_post(keyword: str) -> dict:
    """ONE task on the vendor's queue, as deep as the audit reads. Real money, billed on posting."""
    from core import dataforseo_connector as dfs
    keyword = str(keyword or "").strip()
    if not keyword:
        raise ValueError("a keyword is required")

    def call():
        got = dfs.probe_queue(keyword, "he", SERP_DEPTH)
        return {"asked": {"keyword": keyword, "language": "he", "depth": SERP_DEPTH, "priority": "normal"},
                "task_id": got["id"], "cost_usd": got["cost"], "posted_at": _now()}
    return {"queue_post": _attempt("queue_post", "live", call)}


def queue_collect() -> dict:
    """One look at the posted task (not charged). `seconds_since_post` is OUR
    clock at this look: when `ready` first reads True it is an upper bound on
    the vendor's turnaround, as fine as the looks are frequent."""
    from core import dataforseo_connector as dfs
    posted = _stored().get("queue_post:live") or {}
    if not posted.get("ok") or not posted.get("task_id"):
        raise ValueError("no queued task to collect: run the queue step first")

    def call():
        got = dfs.probe_collect(posted["task_id"])
        waited = round((datetime.now(timezone.utc) - datetime.fromisoformat(posted["posted_at"])).total_seconds(), 1)
        out = {"task_id": posted["task_id"], "ready": got["ready"], "seconds_since_post": waited, "cost_usd_at_posting": posted.get("cost_usd")}
        if got["ready"]:
            out.update(items=len(got["rows"]), rows_without_address=_blind(got["rows"]), sample=_sample(got["rows"]))
        else:
            out.update(vendor_code=got.get("code"), vendor_said=got.get("said"), vendor_says_waiting=got.get("waiting"))
        return out
    return {"queue_collect": _attempt("queue_collect", "live", call)}


def audit_estimate(stored: dict = None) -> dict:
    """What one full audit would cost at the prices the LIVE calls really cost.
    `measured` False names what is still missing."""
    stored = _stored() if stored is None else stored
    lines, missing, total = [], [], 0.0
    for name in ENDPOINTS:
        result = stored.get(f"{name}:live") or {}
        cost = result.get("cost_usd")
        if not result.get("ok") or cost is None:
            missing.append(name)
            continue
        line = round(float(cost) * AUDIT_CALLS[name], 6)
        total += line
        lines.append({"endpoint": name, "calls": AUDIT_CALLS[name], "measured_cost_per_call_usd": float(cost), "usd": line,
                      "measured_at": result.get("at")})
    return {"measured": not missing, "missing": missing, "lines": lines, "total_usd": round(total, 6) if not missing else None,
            "calls_assumed": AUDIT_CALLS,
            "basis": "each endpoint's ONE measured live call multiplied by the calls we assume an audit makes; "
                     "a call that returns more rows can cost more than the one that was measured"}


def report() -> dict:
    """Everything the owner reads before deciding: what is on, today's spend
    and the proposed caps, every stored step with its date, the estimate."""
    from core import dataforseo_budget, dataforseo_connector as dfs
    stored = _stored()
    return {"connector": dfs.status(), "budget": dataforseo_budget.status(), "steps": stored,
            "audit_estimate": audit_estimate(stored),
            "hebrew_volumes": "Google Keyword Planner (the client's own account); never this connector",
            "note": "stored steps are history with their own dates; sandbox rows are dummy data"}
