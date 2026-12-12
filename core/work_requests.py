"""Agent-to-agent work requests (2026-12-07, docs/WORK-REQUESTS.md).

Any agent can ask another agent for work INSIDE THAT AGENT'S OWN DOMAIN. The receiver does the work and hands the
result back; the requester uses it inside his own deliverable and stays the one who faces the client.

    out = work_requests.ask("uri", "yoav", "search_volume", client_id, {"phrases": [...]}, why="organic research")
    if out["status"] == "done": rows = out["output"]["rows"]

THE RULES, each enforced here and not in a prompt:
- THE FENCE: data crosses between agents, roles do not. A request is valid only for a kind of work the RECEIVER
  registered as his own (`register`). Anything else is refused `outside_domain` and nothing runs. What comes back is
  data for the requester; nothing in this module writes to the client (no message, no card, no notification).
- THE CLIENT NEVER SEES THIS: nothing here is client-facing. No client route reads these records.
- ON THE RECORD: every request, refused ones included, and its result are stored (app_settings
  `work_requests:<client id>`, internal work under 0) and listed for the owner (`listing`, the admin page
  /admin/team/, `bash scripts/work_requests.sh`).
- THE PACKAGE: the work is done by the receiver's ordinary functions, so it is metered exactly like the same work
  asked any other way. BEFORE asking for something that costs generation credits the requester's side is checked
  here: an estimate above what is left of the client's monthly package (`core/governance.credits`) is refused
  `over_package`. An estimate is a MEASURED figure (the client's own past work of that kind) or it is absent - then
  the request runs and the record says the cost was not known in advance. No package size set = no gate, recorded.
- NO LOOPS: a chain of requests is at most MAX_DEPTH long, and a request to an agent already in the chain is refused
  `loop` - a loop here would burn credits silently.

A receiver whose work outlives the call (איציק) returns {"waiting": True}; the record stays `waiting` until
`settle()` closes it with what was produced.
"""
import contextvars
import hashlib
import json
import secrets
import threading
import time
from datetime import datetime, timezone

SERVICE_NAME = "work_requests"
PREFIX = "work_requests:"
KEEP = 300
MAX_DEPTH = 3
INTERNAL = 0
TEXT_MAX = 600

# The team. persona = the chat window of that agent (agents/support_agent.PERSONAS); None = no client window.
AGENTS = {
    "johnny": {"persona": "general", "domain": "the client's account as a whole: the business, its goals, the plan"},
    "yoav": {"persona": "google", "domain": "paid search on Google: campaigns, search terms, search volumes, bids"},
    "maya": {"persona": "meta", "domain": "social: the content plan, audiences, what is posted where"},
    "uri": {"persona": "website", "domain": "the client's site and organic search: research, articles, pages"},
    "lior": {"persona": "media", "domain": "production: images, video, music, voices, avatars, editing, branding"},
    "itzik": {"persona": None, "domain": "the system itself: anything broken, a failing connection, data that will not load"},
}
REFUSALS = ("unknown_agent", "to_himself", "outside_domain", "no_client", "too_deep", "loop", "over_package")

_KINDS = {}                       # receiver -> {kind: spec}
_loaded = False
_lock = threading.Lock()
_chain = contextvars.ContextVar("uallak_work_request_chain", default=None)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ─── What each agent does for the others (his own domain, declared by his own code) ──────────────

def register(receiver: str, kind: str, what: str, run, estimate=None, summary=None, needs_client: bool = True):
    """`receiver` offers `kind` to the team. run(client_id, params) -> dict (a failure is {"success": False, ...} or
    an exception). estimate(client_id, params) -> generation credits, MEASURED, or None. summary(output) -> the short
    dict kept on the record (the full output goes to the requester only)."""
    if receiver not in AGENTS:
        raise ValueError(f"unknown agent {receiver}")
    _KINDS.setdefault(receiver, {})[kind] = {"what": what, "run": run, "estimate": estimate, "summary": summary,
                                              "needs_client": needs_client}


def _load():
    """The built-in kinds, registered once, each by the module that owns the work."""
    global _loaded
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        _loaded = True
        register("yoav", "search_volume", "Keyword Planner's monthly searches for exactly these phrases",
                 _yoav_search_volume, summary=lambda o: {k: o.get(k) for k in ("state", "asked") if k in o}
                 | {"measured": len(o.get("rows") or {})})
        register("uri", "organic_research", "the organic research on file for this client (phrases, pages, findings)",
                 lambda cid, p: _stored(f"seo_research:{int(cid)}"), summary=_stored_summary)
        register("maya", "content_plan", "this week's content plan on file for this client",
                 lambda cid, p: _stored(f"content_plan:{int(cid)}"), summary=_stored_summary)
        for module in ("core.production_house", "core.technical_escalation"):
            try:
                __import__(module, fromlist=["register_kinds"]).register_kinds()
            except Exception as e:
                print(f"[{SERVICE_NAME}] {module} did not register its kinds ({type(e).__name__}: {str(e)[:120]})")


def _yoav_search_volume(client_id, params):
    from agents import google_ads_agent
    phrases = [str(p) for p in (params.get("phrases") or []) if str(p).strip()]
    if params.get("with_bids"):
        return google_ads_agent.keyword_volumes(client_id, phrases, with_bids=True)
    return google_ads_agent.keyword_volumes(client_id, phrases)


def _stored(key: str) -> dict:
    value = _read(key)
    return {"success": True, "on_file": value is not None, "value": value}


def _stored_summary(output: dict) -> dict:
    return {"on_file": bool(output.get("on_file"))}


def domains() -> dict:
    """{agent: {"domain", "does": {kind: what}}} - the fence, as data (the admin page and the agents' prompts)."""
    _load()
    return {a: {"domain": spec["domain"], "does": {k: v["what"] for k, v in sorted(_KINDS.get(a, {}).items())}}
            for a, spec in AGENTS.items()}


def agent_of_persona(persona: str) -> str:
    persona = str(persona or "general").strip()
    return next((a for a, spec in AGENTS.items() if spec["persona"] == persona), "")


# ─── Storage (seams for the tests) ───────────────────────────────────────────

def _db():
    # THE ONE DATABASE CLIENT EVERY OTHER MODULE USES (fixed 2026-12-12). Until then this read its address and key
    # from `config.secrets` - a file that is in .gitignore and is NOT in the deployed image - so every read and write
    # of this store raised on the running service: work requests, owed answers (core/no_wall), the operator's queue
    # (core/technical_escalation) and the client's music / voices / sounds shelves (core/audio_library), which is
    # why that page could not load. tests/test_work_requests_store.py fails if the import comes back anywhere.
    from core import admin_service
    return admin_service._db()


def _read(key: str):
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    return rows[0].get("value") if rows else None


def _write(key: str, value):
    _db().table("app_settings").upsert({"key": key, "value": value}, on_conflict="key").execute()


def _keys() -> list:
    rows = _db().table("app_settings").select("key").like("key", PREFIX + "%").execute().data or []
    return [r["key"] for r in rows]


def _owner(client_id) -> int:
    try:
        return int(client_id) if client_id else INTERNAL
    except (TypeError, ValueError):
        return INTERNAL


def _save(record: dict):
    """Insert or replace ONE record in its client's list. Never raises: the work is not lost with the note of it,
    but a record that could not be written is said out loud."""
    key = f"{PREFIX}{_owner(record.get('client_id'))}"
    try:
        with _lock:
            rows = _read(key)
            rows = rows if isinstance(rows, list) else []
            rows = [r for r in rows if r.get("id") != record["id"]] + [record]
            _write(key, rows[-KEEP:])
    except Exception as e:
        print(f"[{SERVICE_NAME}] request {record.get('id')} ({record.get('requester')} -> {record.get('receiver')} "
              f"{record.get('kind')}, {record.get('status')}) was NOT recorded ({type(e).__name__})")


def _clip(value, depth: int = 0):
    """What is kept of params / a result: short, and never a secret (core/redaction)."""
    if isinstance(value, dict) and depth < 3:
        return {str(k)[:60]: _clip(v, depth + 1) for k, v in list(value.items())[:20]}
    if isinstance(value, (list, tuple)) and depth < 3:
        return [_clip(v, depth + 1) for v in list(value)[:20]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    text = str(value)
    try:
        from core.redaction import redact
        text = redact(text)
    except Exception:
        pass
    return text[:TEXT_MAX]


def _digest(receiver: str, kind: str, params: dict) -> str:
    try:
        body = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        body = str(params)
    return hashlib.sha256(f"{receiver}|{kind}|{body}".encode("utf-8")).hexdigest()[:16]


# ─── The package ─────────────────────────────────────────────────────────────

def _credits_left(client_id):
    """What is left of this month's package, or None when no package size is set / it could not be read."""
    try:
        from core import governance
        state = governance.credits(int(client_id))
        return state.get("left") if state.get("readable") else None
    except Exception:
        return None


def package_check(client_id, estimate) -> dict:
    """{"ok", "estimate", "left", "basis"}: the requester's duty before asking for something that costs credits."""
    if estimate is None:
        return {"ok": True, "estimate": None, "left": None, "basis": "cost_not_known_in_advance"}
    left = _credits_left(client_id) if client_id else None
    if left is None:
        return {"ok": True, "estimate": estimate, "left": None, "basis": "no_package_size_set"}
    return {"ok": float(estimate) <= float(left), "estimate": estimate, "left": left, "basis": "package"}


# ─── Asking ──────────────────────────────────────────────────────────────────

def ask(requester: str, receiver: str, kind: str, client_id=None, params: dict = None, why: str = "") -> dict:
    """ONE request, start to finish. Returns the record plus `output` (the receiver's full answer, for the requester
    only). status: done | failed | waiting | refused (`refusal` names why; nothing ran). Never raises."""
    _load()
    params = params if isinstance(params, dict) else {}
    parent = _chain.get()
    chain = list(parent["agents"]) if parent else [requester]
    record = {"id": secrets.token_hex(6), "at": _now(), "requester": requester, "receiver": receiver, "kind": kind,
              "client_id": _owner(client_id) or None, "why": _clip(why), "params": _clip(params),
              "chain": chain + [receiver], "parent": parent["id"] if parent else None, "status": "refused"}

    def refuse(code: str, detail: str = "") -> dict:
        record.update(refusal=code, detail=_clip(detail))
        _save(record)
        print(f"[{SERVICE_NAME}] REFUSED {code}: {requester} -> {receiver} {kind} (client {record['client_id']}) {detail}")
        return {**record, "output": None}

    if requester not in AGENTS or receiver not in AGENTS:
        return refuse("unknown_agent")
    if requester == receiver:
        return refuse("to_himself")
    spec = _KINDS.get(receiver, {}).get(kind)
    if not spec:
        return refuse("outside_domain", f"{receiver} does: {', '.join(sorted(_KINDS.get(receiver, {}))) or 'nothing on request'}")
    if spec["needs_client"] and not record["client_id"]:
        return refuse("no_client")
    if receiver in chain:
        return refuse("loop", " -> ".join(chain + [receiver]))
    if len(chain) > MAX_DEPTH:
        return refuse("too_deep", " -> ".join(chain + [receiver]))
    estimate = None
    if spec["estimate"]:
        try:
            estimate = spec["estimate"](record["client_id"], params)
        except Exception as e:
            print(f"[{SERVICE_NAME}] {receiver}.{kind}: the estimate failed ({type(e).__name__}) - treated as not known")
    check = package_check(record["client_id"], estimate)
    record["package"] = check
    if not check["ok"]:
        return refuse("over_package", f"estimate {check['estimate']} > left {check['left']}")

    record["status"] = "running"
    _save(record)
    started = time.time()
    token = _chain.set({"id": record["id"], "agents": chain + [receiver]})
    output = None
    try:
        output = spec["run"](record["client_id"], params)
        if not isinstance(output, dict):
            output = {"value": output}
        if output.get("waiting"):
            record["status"] = "waiting"
        elif output.get("success") is False or output.get("state") in ("error", "refused", "not_sent", "not_connected"):
            record["status"] = "failed"
        else:
            record["status"] = "done"
    except Exception as e:
        record["status"] = "failed"
        output = {"success": False, "errors": [f"{type(e).__name__}: {str(e)[:300]}"]}
    finally:
        _chain.reset(token)
    record["seconds"] = round(time.time() - started, 2)
    try:
        record["result"] = _clip(spec["summary"](output) if spec["summary"] else
                                 {k: v for k, v in output.items() if k in ("success", "state", "file_id", "link", "kind", "credits")})
    except Exception:
        record["result"] = {}
    if record["status"] == "failed":
        record["error"] = _clip("; ".join(str(e) for e in (output.get("errors") or [])) or output.get("error") or output.get("state") or "")
    if isinstance(output.get("credits"), (int, float)):
        record["credits_used"] = output["credits"]
    if record["status"] != "waiting":
        record["closed_at"] = _now()
    _save(record)
    return {**record, "output": output}


def settle(client_id, request_id: str, status: str, result: dict) -> bool:
    """Closes a `waiting` request with what was PRODUCED (a receiver whose work outlived the call)."""
    key = f"{PREFIX}{_owner(client_id)}"
    try:
        rows = _read(key)
        for record in rows if isinstance(rows, list) else []:
            if record.get("id") == request_id and record.get("status") == "waiting":
                record.update(status=status if status in ("done", "failed") else "failed", result=_clip(result),
                              closed_at=_now())
                _save(record)
                return True
    except Exception as e:
        print(f"[{SERVICE_NAME}] request {request_id} was not settled ({type(e).__name__})")
    return False


def current() -> dict:
    """The request this code is running inside ({} outside one): a receiver reads its own id here."""
    return dict(_chain.get() or {})


# ─── The owner's view ────────────────────────────────────────────────────────

def listing(client_id=None, limit: int = 100) -> list:
    """Newest first. One client, or everyone's (client_id None)."""
    try:
        keys = [f"{PREFIX}{_owner(client_id)}"] if client_id is not None else _keys()
        rows = []
        for key in keys:
            value = _read(key)
            rows.extend(value if isinstance(value, list) else [])
    except Exception as e:
        print(f"[{SERVICE_NAME}] the requests were not read ({type(e).__name__})")
        return []
    rows.sort(key=lambda r: str(r.get("at") or ""), reverse=True)
    return rows[:max(1, min(int(limit or 100), 500))]


def waiting() -> list:
    return [r for r in listing(limit=500) if r.get("status") == "waiting"]
