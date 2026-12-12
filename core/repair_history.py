"""Repair history: every fault from the moment it appeared to the moment it closed, and what the fix COST
(the owner, 2026-12-12) - READ ONLY.

`core/operator_history` is the operator's time line (everything he did). This is the other question: ONE ROW PER
FAULT. For each: who raised it and when, for which client, what broke, who handled it, how long it sat before it was
picked up and how long until it closed, the state it is in NOW, what the fix actually changed (the code change with
its files and its own state, or what he answered), and what it cost.

A case is one of:
- a request addressed to the operator (an agent passed him a problem, or an alert reached him with no agent behind it);
- a code change proposed in the owner's own chat with him (the owner raised it);
- a client's question an agent could not answer where NOTHING was opened (core/no_wall `not_opened`): shown so that a
  fault nobody is working on is visible as exactly that.

THE COST. Three bases, always named, never mixed and never a zero in place of "not measured":
- "cost_rows"       every cost row written while the fault was worked carries the request's id
                     (technical_escalation: cost_action "repair" / "repair_answer" -> details.action_ref): the
                     operator's model runs, the agent's second answer to the client, anything else metered on the way;
- "operator_run"    for a fault worked BEFORE that labelling existed: the operator's own measurement of the run
                     (operator_messages meta.metrics of the reply to that request);
- "proposing_turn"  a change raised in the owner's chat: the message that proposed it ONLY - the questions before it
                     are not attributed to it;
- "not_measured"    nothing on record.
USD is the record; uallak credits = USD at the owner's own rate (core/spend), absent when the rate is not set.
Work the model did not pay for per call (reading logs, the database, GitHub) has no per-call price here and is listed
as the tools he ran, not priced.

Nothing here writes; nothing here reaches a client. Admin routes only.
"""
import re
from datetime import datetime, timezone

SERVICE_NAME = "repair_history"
LIMIT_DEFAULT, LIMIT_MAX = 100, 300
TEXT_MAX = 500
OPEN_STATES = ("queued", "waiting", "change_waits_for_owner", "shipping", "nothing_open")
_REQUEST_ID = re.compile(r"Request id: (?P<id>[A-Za-z0-9_\-]+)\.")
_CLIENT = re.compile(r"\bclient (\d+)\b")
_SOURCE = re.compile(r"\[direct: ?(?P<source>[^\]]+)\]")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clip(value, limit: int = TEXT_MAX) -> str:
    return " ".join(str(value or "").split())[:limit]


def _when(stamp):
    try:
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        return then if then.tzinfo else then.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _seconds(start, end):
    a, b = _when(start), _when(end)
    return None if not a or not b else max(0, int((b - a).total_seconds()))


def _what(text: str) -> str:
    """The fault in the reporter's words, without our own framing lines."""
    text = str(text or "")
    text = text.replace("[UNCLASSIFIED ALERT]", "").strip()
    return _clip(_SOURCE.sub("", text), TEXT_MAX)


# ─── The sources (each a seam for the tests; an unreadable one is NAMED) ─────

def _requests() -> list:
    from core import work_requests
    return [r for r in work_requests.listing(None, 500) if r.get("receiver") == "itzik"]


def _queue() -> dict:
    from core import technical_escalation
    state = technical_escalation._read() or {}
    return {"queue": state.get("queue") or [], "shipping": state.get("shipping") or []}


def _changes() -> list:
    from core import operator_changes
    return [operator_changes.public(c) for c in operator_changes.recent(40)]


def _messages() -> list:
    from core import operator_agent
    return (operator_agent._db().table(operator_agent.TABLE)
            .select("id, created_at, role, kind, content, cards, meta").order("id", desc=True).limit(600)
            .execute().data or [])


def _cost_rows() -> list:
    """Every cost row labelled as part of a repair, newest first."""
    from core import cost_tracker, technical_escalation
    rows = []
    for action in (technical_escalation.REPAIR_ACTION, technical_escalation.REPAIR_ANSWER_ACTION):
        rows += (cost_tracker._db().table("client_costs").select("id, client_id, category, amount, details, created_at")
                 .eq("details->>action", action).order("created_at", desc=True).limit(3000).execute().data or [])
    return rows


def _unopened() -> list:
    from core import no_wall
    out = []
    for cid in no_wall.clients_with_items()[:200]:
        for item in no_wall._read(cid):
            if item.get("status") in ("owed", "not_opened", "answered"):
                out.append({"client_id": cid, **item})
    return out


def _rate() -> dict:
    from core import spend
    return spend.rates()


# ─── Cost ────────────────────────────────────────────────────────────────────

def _costs_by_request(rows: list, rate: dict) -> dict:
    """request id -> {"usd", "rows", "model_calls", "by": {category: usd}, "unpriced": n} from the labelled rows."""
    from core import spend
    out = {}
    for row in rows:
        details = row.get("details") if isinstance(row.get("details"), dict) else {}
        ref = str(details.get("action_ref") or "")
        if not ref:
            continue
        usd, _basis = spend.row_money(row.get("category"), details, row.get("amount"), rate)
        entry = out.setdefault(ref, {"usd": 0.0, "rows": 0, "model_calls": 0, "by": {}, "unpriced": 0})
        entry["rows"] += 1
        if "input_tokens" in details or "output_tokens" in details:
            entry["model_calls"] += 1
        if usd is None:
            entry["unpriced"] += 1                  # a row with no money figure: counted, never priced as zero
            continue
        entry["usd"] += float(usd)
        part = "answer_to_the_client" if details.get("action") == "repair_answer" else str(row.get("category") or "other")
        entry["by"][part] = round(entry["by"].get(part, 0.0) + float(usd), 6)
    return out


def _runs_by_request(messages: list) -> tuple:
    """(request id -> the operator's own measurement of that run, change id -> the turn that proposed it).
    `messages` newest first."""
    ordered = sorted(messages, key=lambda r: r.get("id") or 0)
    runs, turns = {}, {}
    for at, row in enumerate(ordered):
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        metrics = meta.get("metrics") if isinstance(meta.get("metrics"), dict) else None
        if row.get("role") == "owner":
            found = _REQUEST_ID.search(str(row.get("content") or ""))
            if not found:
                continue
            reply = next((r for r in ordered[at + 1:at + 4] if r.get("role") == "operator"
                          and isinstance((r.get("meta") or {}).get("metrics"), dict)), None)
            if reply:
                runs[found.group("id")] = dict(reply["meta"]["metrics"], at=reply.get("created_at"))
        elif metrics:
            for card in row.get("cards") or []:
                change = card.get("change") if isinstance(card, dict) and card.get("type") == "change" else None
                if isinstance(change, dict) and change.get("id") and change["id"] not in turns:
                    turns[str(change["id"])] = dict(metrics, at=row.get("created_at"))
    return runs, turns


def _cost(usd, basis: str, rate: dict, **more) -> dict:
    from core import spend
    out = {"basis": basis, "usd": None if usd is None else round(float(usd), 5),
           "credits": None, **{k: v for k, v in more.items() if v not in (None, "", [], {})}}
    credits = spend.to_credits(usd, rate) if usd is not None else None
    if credits is not None:
        out["credits"] = round(credits, 2)
    return out


def _request_cost(request: dict, labelled: dict, runs: dict, rate: dict) -> dict:
    rid = str(request.get("id") or "")
    result = request.get("result") if isinstance(request.get("result"), dict) else {}
    tools = result.get("tools") or []
    if labelled.get(rid):
        entry = labelled[rid]
        return _cost(entry["usd"], "cost_rows", rate, model_calls=entry["model_calls"], parts=entry["by"],
                     unpriced_rows=entry["unpriced"], tools=tools)
    run = result.get("run") if isinstance(result.get("run"), dict) else runs.get(rid) or {}
    if run.get("cost_usd") is not None:
        return _cost(run.get("cost_usd"), "operator_run", rate, model_calls=run.get("calls"),
                     seconds=run.get("seconds"), model=run.get("model"), tools=tools)
    return _cost(None, "not_measured", rate, tools=tools)


# ─── The cases ───────────────────────────────────────────────────────────────

def _change_view(change: dict) -> dict:
    if not change:
        return {}
    return {k: change.get(k) for k in ("id", "title", "what_he", "why_he", "status", "files", "pr_url", "error",
                                       "closed_reason", "autonomous", "created_at", "updated_at", "deployed_by")
            if change.get(k) not in (None, "", [])}


def _request_state(request: dict, queued: set, shipping: set, change: dict) -> str:
    rid, status = str(request.get("id") or ""), str(request.get("status") or "")
    if rid in queued:
        return "queued"
    if rid in shipping:
        return "shipping"
    if status == "waiting":
        return "waiting"
    if status in ("refused", "failed"):
        return status
    if change:
        state = str(change.get("status") or "")
        if state in ("proposed", "pr_open", "deploy_held"):
            return "change_waits_for_owner"
        if state == "deployed":
            return "fixed_and_deployed"
        if state == "deploy_failed":
            return "deploy_failed"
        if state in ("merged", "deploying"):
            return "shipping"
        if state == "closed":
            return "change_withdrawn"
    result = request.get("result") if isinstance(request.get("result"), dict) else {}
    if result.get("state") == "already_reported":
        return "folded_into_an_earlier_one"
    return "answered_no_code_change"


def _from_request(request: dict, queue: dict, changes: dict, labelled: dict, runs: dict, rate: dict, now) -> dict:
    params = request.get("params") if isinstance(request.get("params"), dict) else {}
    result = request.get("result") if isinstance(request.get("result"), dict) else {}
    what = str(params.get("what") or request.get("why") or "")
    system = what.startswith("[UNCLASSIFIED ALERT]") or "[direct:" in what[:80]
    source = _SOURCE.search(what[:200])
    change = changes.get(str(result.get("change_id") or "")) or {}
    queued = {str(q.get("request_id")) for q in queue.get("queue") or []}
    shipping = {str(s.get("request_id")) for s in queue.get("shipping") or []}
    state = _request_state(request, queued, shipping, change)
    started = result.get("started_at") or (runs.get(str(request.get("id"))) or {}).get("at")
    closed = request.get("closed_at") if state not in OPEN_STATES else None
    events = [{"at": request.get("at"), "what": "raised"}]
    if started:
        events.append({"at": started, "what": "picked_up"})
    if change:
        events.append({"at": change.get("created_at"), "what": "change_proposed"})
        if change.get("status") in ("deployed", "deploy_failed", "closed") and change.get("updated_at"):
            events.append({"at": change.get("updated_at"), "what": "change_" + str(change.get("status"))})
    if closed:
        events.append({"at": closed, "what": "closed"})
    return {
        "id": "request:" + str(request.get("id") or ""), "kind": "request",
        "raised_at": request.get("at"), "raised_by": "system" if system else "agent",
        "raised_by_name": (source.group("source").strip() if source else "") if system else str(request.get("requester") or ""),
        "client_id": request.get("client_id") or None, "what_broke": _what(what),
        "client_waiting": "A CLIENT IS WAITING" in what,
        "handled_by": "itzik", "state": state, "open": state in OPEN_STATES,
        "picked_up_at": started, "closed_at": closed,
        "waited_seconds": _seconds(request.get("at"), started) if started
        else _seconds(request.get("at"), now.isoformat()) if state in ("queued", "waiting") else None,
        "took_seconds": _seconds(request.get("at"), closed) if closed
        else _seconds(request.get("at"), now.isoformat()) if state in OPEN_STATES else None,
        "what_was_done": _clip(result.get("answer") or result.get("note") or request.get("refusal")
                               or result.get("error") or "", 900),
        "code_change": _clip(result.get("code_change") or "", 300), "change": _change_view(change),
        "events": [e for e in events if e.get("at")],
        "cost": _request_cost(request, labelled, runs, rate)}


def _from_owner_change(change: dict, turns: dict, rate: dict, now) -> dict:
    status = str(change.get("status") or "")
    state = {"proposed": "change_waits_for_owner", "pr_open": "change_waits_for_owner", "deploy_held": "change_waits_for_owner",
             "merged": "shipping", "deploying": "shipping", "deployed": "fixed_and_deployed",
             "deploy_failed": "deploy_failed", "closed": "change_withdrawn"}.get(status, status or "unknown")
    closed = change.get("updated_at") if state not in OPEN_STATES else None
    turn = turns.get(str(change.get("id"))) or {}
    cost = (_cost(turn.get("cost_usd"), "proposing_turn", rate, model_calls=turn.get("calls"),
                  seconds=turn.get("seconds"), model=turn.get("model"))
            if turn.get("cost_usd") is not None else _cost(None, "not_measured", rate))
    events = [{"at": change.get("created_at"), "what": "change_proposed"}]
    if closed:
        events.append({"at": closed, "what": "change_" + status})
    return {
        "id": "change:" + str(change.get("id") or ""), "kind": "owner_change",
        "raised_at": change.get("created_at"), "raised_by": "owner", "raised_by_name": "",
        "client_id": None, "what_broke": _clip(change.get("why_he") or change.get("title"), TEXT_MAX),
        "client_waiting": False, "handled_by": "itzik", "state": state, "open": state in OPEN_STATES,
        "picked_up_at": change.get("created_at"), "closed_at": closed, "waited_seconds": 0,
        "took_seconds": _seconds(change.get("created_at"), closed or now.isoformat()),
        "what_was_done": _clip(change.get("what_he") or "", 900), "code_change": "",
        "change": _change_view(change), "events": events, "cost": cost}


def _from_unopened(item: dict, rate: dict, now) -> dict:
    return {
        "id": "gap:" + str(item.get("client_id")) + ":" + str(item.get("id") or ""), "kind": "nothing_open",
        "raised_at": item.get("at"), "raised_by": "agent",
        "raised_by_name": {"general": "johnny", "google": "yoav", "meta": "maya", "website": "uri",
                           "media": "lior"}.get(str(item.get("persona") or ""), str(item.get("persona") or "")),
        "client_id": item.get("client_id"),
        "what_broke": _clip(f"{item.get('question') or ''} | missing: {item.get('gap') or ''}", TEXT_MAX),
        "client_waiting": False, "handled_by": "", "state": "nothing_open", "open": True,
        "picked_up_at": None, "closed_at": None, "waited_seconds": _seconds(item.get("at"), now.isoformat()),
        "took_seconds": _seconds(item.get("at"), now.isoformat()),
        "what_was_done": _clip("the request to the operator did not open: " + str(item.get("why") or ""), 400),
        "code_change": "", "change": {}, "events": [{"at": item.get("at"), "what": "raised"}],
        "cost": _cost(None, "not_measured", rate)}


def _operator_name() -> str:
    """The name the owner knows the operator by (the pages' shared renderer holds no name of its own)."""
    try:
        from core import operator_agent
        return str(operator_agent.DISPLAY_NAME)
    except Exception:
        return ""


def _read(name: str, fn, default, unread: list):
    try:
        return fn()
    except Exception as e:
        unread.append(f"{name} ({type(e).__name__})")
        return default


def view(client_id=None, limit: int = LIMIT_DEFAULT, only_open: bool = False) -> dict:
    """{"cases": newest first, "totals", "rate_set", "unread"}. One client, or every client (client_id None).
    Never raises: a source that could not be read is named in `unread`, and what depends on it says so."""
    unread, now = [], _now()
    requests = _read("requests", _requests, [], unread)
    queue = _read("queue", _queue, {"queue": [], "shipping": []}, unread)
    changes = {str(c.get("id")): c for c in _read("code changes", _changes, [], unread)}
    messages = _read("operator messages", _messages, [], unread)
    labelled_rows = _read("cost rows", _cost_rows, [], unread)
    gaps = _read("owed answers", _unopened, [], unread)
    rate = _read("rates", _rate, {}, unread) or {}
    labelled = _costs_by_request(labelled_rows, rate) if labelled_rows else {}
    try:
        runs, turns = _runs_by_request(messages)
    except Exception as e:
        runs, turns = {}, {}
        unread.append(f"operator runs ({type(e).__name__})")

    cases, used_changes = [], set()
    for request in requests:
        case = _from_request(request, queue, changes, labelled, runs, rate, now)
        if case["change"].get("id"):
            used_changes.add(str(case["change"]["id"]))
        cases.append(case)
    for cid, change in changes.items():
        if cid not in used_changes and not change.get("autonomous"):
            cases.append(_from_owner_change(change, turns, rate, now))
    owed_requests = {str(g.get("request_id")): g for g in gaps if g.get("request_id")}
    for case in cases:
        gap = owed_requests.get(case["id"].split(":", 1)[1]) if case["kind"] == "request" else None
        if gap:
            case["client_answer"] = "answered" if gap.get("status") == "answered" else "still_owed"
            case["client_id"] = case["client_id"] or gap.get("client_id")
    cases += [_from_unopened(g, rate, now) for g in gaps if g.get("status") == "not_opened"]

    if client_id not in (None, ""):
        try:
            wanted = int(client_id)
            cases = [c for c in cases if int(c.get("client_id") or 0) == wanted]
        except (TypeError, ValueError):
            cases = []
    if only_open:
        cases = [c for c in cases if c["open"]]
    name = _operator_name()
    for case in cases:
        case["handled_by_name"] = name if case.get("handled_by") else ""
    cases.sort(key=lambda c: str(c.get("raised_at") or ""), reverse=True)

    measured = [c for c in cases if c["cost"]["usd"] is not None]
    usd = round(sum(c["cost"]["usd"] for c in measured), 4)
    credits = [c["cost"]["credits"] for c in measured if c["cost"]["credits"] is not None]
    states = {}
    for c in cases:
        states[c["state"]] = states.get(c["state"], 0) + 1
    totals = {"cases": len(cases), "open": sum(1 for c in cases if c["open"]),
              "cost_measured_cases": len(measured), "cost_not_measured_cases": len(cases) - len(measured),
              "usd": usd, "credits": round(sum(credits), 2) if credits and len(credits) == len(measured) else None,
              "by_state": states}
    return {"cases": cases[:max(1, min(int(limit or LIMIT_DEFAULT), LIMIT_MAX))], "totals": totals,
            "rate_set": bool(rate.get("unit")), "unread": unread, "as_of": now.isoformat()}
