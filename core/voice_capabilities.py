"""What each agent can actually set in motion, in the WRITTEN chat and in a VOICE call - READ ONLY (the owner,
2026-12-12: an agent said in a call that he has no card for music, while the card exists in the running code).

Built from the SAME functions the chat turn uses, at the moment it is asked: `client_state.snapshot` ->
`agent_actions.available(client_id, "client_chat", ...)` -> `for_persona` -> `reply_guards.card_allowed`. So the list
here IS the `available_actions` a written turn of that agent carries right now, on the running version. No model call,
nothing stored, nothing started.

A spoken turn is the written chat's own turn (api_server._voice_client_brain -> _client_chat_turn inside
`voice_mode.on()`), so it carries the same list. What differs in a call, per action (`in_a_call`):
- "opens_card_waits_for_written_click"  the agent can open the card while talking; it is stored and waits in the
                                        written chat. Nothing runs until the button is clicked there
                                        (`agent_actions.decide` refuses inside a voice turn).
- "starts_by_itself"                    research inside the package: proposing it starts it, in writing and in a call.
- "runs_on_ask_in_writing_only"         in writing the request itself is the yes; in a call it becomes a waiting card.
- "staff_request"                       a request to the team: opened the same way in both.
Two cases carry NO action list at all, in writing and in a call alike: a message routed "simple" (a greeting, a
thanks, an "ok" - and in a call every short acknowledgement), and the continuation pieces of a long spoken answer.

The operator (Itzik): in writing a message classified "write" gets every tool; a SPOKEN message is capped to "read",
so the change tools do not exist in a call.
"""

SERVICE_NAME = "voice_capabilities"
PERSONAS = ("general", "google", "meta", "website", "media")


def _in_a_call(name: str, row: dict, spec: dict) -> str:
    if row.get("approver") == "none":
        return "starts_by_itself"
    if row.get("approver") == "staff":
        return "staff_request"
    return "runs_on_ask_in_writing_only" if spec.get("runs_on_ask") else "opens_card_waits_for_written_click"


def _operator() -> dict:
    from core import operator_agent
    written = [t["name"] for t in operator_agent.tools_for("write")]
    spoken = [t["name"] for t in operator_agent.tools_for("read")]
    return {"written": written, "in_a_call": spoken,
            "written_only": [n for n in written if n not in spoken],
            "note": "A spoken message is capped to read: no code change, no draft submit or cancel, no continue."}


def turn_check(client_id: int, persona: str, message: str) -> dict:
    """WHAT ONE AGENT WOULD ANSWER RIGHT NOW to one message, in DRY RUN (the real turn: the same prompt, data, history
    and model - but nothing stored, no card, no alert), next to what could be steering him: how many of his own lines in
    today's thread say "not yet / getting it sorted", and the answers recorded as owed. One model turn (two when the
    second look runs). Never raises."""
    out = {"client_id": int(client_id), "persona": persona, "message": message}
    try:
        from agents import support_agent
        if persona == "general":
            got = support_agent.answer_support_question(int(client_id), message, dry_run=True)
        else:
            got = support_agent.answer_persona_question(int(client_id), persona, message, dry_run=True)
        out["answer"] = {k: got.get(k) for k in ("reply", "proposed_action", "capability_gap", "second_look", "data_topic")}
    except Exception as e:
        out["answer"] = {"error": type(e).__name__}
    try:
        from agents import support_agent
        from agents.client_agent import get_client
        from core import no_wall
        client = get_client(int(client_id)) or {}
        history, previous = support_agent._thread_context(int(client_id), client.get("chat_started_at"),
                                                          channel=support_agent.persona_channel(persona))
        closings = [line for table in (no_wall.NOT_YET, no_wall.SORTING) for line in table.values()]
        said = [str(h.get("content") or h.get("text") or h) for h in history or []]
        out["thread"] = {"messages_in_todays_window": len(said),
                         "his_lines_saying_not_yet_or_getting_it_sorted": sum(1 for s in said if any(c in s for c in closings)),
                         "earlier_days_summaries": len(previous or [])}
        items = no_wall._read(int(client_id))
        out["owed_answers"] = {}
        for item in items:
            if item.get("persona") == persona:
                key = str(item.get("status") or "?")
                out["owed_answers"][key] = out["owed_answers"].get(key, 0) + 1
    except Exception as e:
        out["thread"] = {"error": type(e).__name__}
    return out


def view(client_id: int, look_for: str = "create_music") -> dict:
    """{"personas": {persona: {"agent", "actions": [{"name", "approver", "in_a_call"}], "has": bool}}, "operator",
    "state_read"}. `look_for` = one action name answered per persona (`has`). Never raises: a failed account read is
    said (`state_read` False = the written chat itself would carry NO action list on such a turn)."""
    from core import agent_actions, reply_guards
    from core.no_wall import PERSONA_AGENT
    out = {"client_id": int(client_id), "looked_for": look_for, "personas": {}, "state_read": True, "error": ""}
    try:
        from agents.client_agent import get_client
        from core import client_state
        client = get_client(int(client_id))
        state = client_state.snapshot(int(client_id))
        offered = agent_actions.available(int(client_id), "client_chat", state, client=client)
    except Exception as e:
        out.update(state_read=False, error=type(e).__name__)
        offered = []
    for persona in PERSONAS:
        rows = [a for a in agent_actions.for_persona(offered, persona)
                if reply_guards.card_allowed(persona, a.get("name"))]
        actions = [{"name": a["name"], "approver": a.get("approver"),
                    "in_a_call": _in_a_call(a["name"], a, agent_actions.ACTIONS.get(a["name"]) or {})} for a in rows]
        out["personas"][persona] = {"agent": PERSONA_AGENT.get(persona, persona), "count": len(actions),
                                    "has": any(a["name"] == look_for for a in actions), "actions": actions}
    spec = agent_actions.ACTIONS.get(look_for)
    out["looked_for_exists_in_code"] = bool(spec)
    out["looked_for_personas"] = list((spec or {}).get("personas") or []) or "every agent"
    try:
        out["operator"] = _operator()
    except Exception as e:
        out["operator"] = {"error": type(e).__name__}
    return out
