"""WHERE THE WAIT IN A VOICE CALL GOES - one call, turn by turn, part by part (the owner, 2026-12-07; docs/VOICE.md).

MEASUREMENT ONLY. Nothing here changes how a call runs; it reads what a call stored and lays it out.

The report said "5.24 seconds from the client finishing to the agent answering" while the owner waited over a minute.
That figure was the page's stopwatch to the FIRST thing the agent said - and past the wait the first thing is the
holding line ("I am looking into it"), not the answer. The real answer, the time until it was ready, and whether it
was ever spoken were not timed at all. They are now:

  the PAGE (its own clock)  the client's words appeared -> the agent's text arrived -> speech started
  OUR SERVER                the turn reached us -> stood in line -> the agent's own turn (and INSIDE it: its stages,
                            every model call, every data read by name) -> the answer was ready -> it was handed to
                            the line (directly / when he came back / NEVER)

Two clocks are involved (the client's device and our server). They are compared as they are; a difference of a
second between them is the devices' clocks, and is said so in the output.

WHAT IS NOT MEASURABLE FROM HERE, said as that and never estimated: how long the vendor listened and transcribed
before the client's words appeared (the page sees the transcript, not the end of the sound), and the vendor's own
speech synthesis apart from the network (the page sees speech start).
"""
from core import voice_session as vs

SERVICE_NAME = "voice_trace"


def _sessions(client_id=None, limit: int = 10) -> list:
    """The latest ended calls (newest first) from the voice log: [{"session", "agent", "client_id", "started_at"}]."""
    from core import voice_meter
    convs = (voice_meter._read().get("conversations") or [])
    if client_id is not None:
        convs = [c for c in convs if str(c.get("client_id")) == str(client_id)]
    return [{k: c.get(k) for k in ("session", "agent", "client_id", "started_at", "seconds")} for c in reversed(convs[-limit:])]


def _s(a, b):
    return round(b - a, 2) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None


def _near(marks: list, event: str, after_ms: float, before_ms: float = None):
    """The first page mark of this kind at or after a moment (page clock, epoch ms)."""
    for m in marks:
        if m.get("e") == event and m["t"] >= after_ms and (before_ms is None or m["t"] < before_ms):
            return m["t"]
    return None


def breakdown(row: dict) -> dict:
    """One stored call -> its real turns, each with every part that was timed, and the part that held the most."""
    turns = row.get("turns") or []
    marks = sorted(row.get("marks") or [], key=lambda m: m["t"])
    traces = list(row.get("traces") or [])                      # answers that were OWED (he came back, or never did)
    spoken_at = {}
    for t in turns:
        for trace in t.get("traces") or []:
            traces.append(trace)
            spoken_at[trace["k"]] = {"at": t.get("at"), "how": "directly"}
    came_back = sorted((t for t in turns if t.get("came_back") and t.get("at")), key=lambda t: t["at"])
    holding = {t.get("k"): t for t in turns if t.get("late")}
    out = []
    for trace in sorted(traces, key=lambda t: t.get("in") or 0):
        key, t_in, ready = trace.get("k"), trace.get("in"), trace.get("ready")
        said = spoken_at.get(key)
        if not said and trace.get("owed"):
            back = next((t for t in came_back if ready and t["at"] >= ready - 0.5), None)
            said = {"at": back["at"], "how": "he came back with it" + (" (the page nudged)" if back.get("nudge") else "")} if back else None
        hold = holding.get(key)
        inside = trace.get("inside") or {}
        # the page's side of the same turn: the client's words appeared just before the turn reached us
        page_user = max((m["t"] for m in marks if m["e"] == "user" and t_in and m["t"] <= t_in * 1000 + 3000), default=None)
        page_text = _near(marks, "agent", (said["at"] - 1) * 1000) if said and said.get("at") else None
        page_voice = _near(marks, "speaking", (said["at"] - 1) * 1000) if said and said.get("at") else None
        parts = {
            "page_words_appeared_to_server_got_the_turn_s": _s(page_user / 1000.0, t_in) if page_user else None,   # two clocks
            "stood_in_line_s": round((trace.get("queued_ms") or 0) / 1000.0, 2),
            "the_agents_turn_s": round((trace.get("brain_ms") or 0) / 1000.0, 2),
            "answer_ready_to_handed_to_the_line_s": _s(ready, said["at"]) if said and said.get("at") else None,
            "handed_to_the_line_to_speech_started_s": _s(said["at"], page_voice / 1000.0) if said and said.get("at") and page_voice else None,  # two clocks
        }
        stages = {k: round(v / 1000.0, 2) for k, v in (inside.get("stages") or {}).items() if isinstance(v, (int, float))}
        turn = {
            "heard_chars": trace.get("heard_chars"),
            "parts_seconds": parts,
            "inside_the_agents_turn": {
                "route": inside.get("route"), "model": inside.get("route_model"), "stages_seconds": stages,
                "model_calls": [{"model": c.get("model"), "seconds": round((c.get("ms") or 0) / 1000.0, 2), "tokens_in": c.get("in"),
                                 "tokens_out": c.get("out"), "kind": c.get("kind")} for c in inside.get("calls") or []],
                "data_reads_side_by_side": [{"name": r.get("name"), "seconds": round((r.get("ms") or 0) / 1000.0, 2),
                                             **({"failed": True} if r.get("failed") else {})} for r in inside.get("reads") or []],
            } if inside else "not timed (the owner's operator, or a turn that failed before its timing closed)",
            "said_he_is_looking_into_it": ({"after_s": _s(hold.get("in"), hold.get("at")), "in_his_own_words": bool(hold.get("own_words")),
                                           **({"why_not": hold.get("own_why")} if hold.get("own_why") else {})} if hold else None),
            "the_answer": ({"spoken": True, "how": said["how"], "seconds_from_the_turn_reaching_us": _s(t_in, said["at"]),
                            "seconds_from_the_clients_words_on_the_page_to_speech": _s(page_user / 1000.0, page_voice / 1000.0) if page_user and page_voice else None,
                            "text_arrived_on_the_page": bool(page_text)}
                           if said else {"spoken": False, "ready_after_s": _s(t_in, ready),
                                         "what_happened": (
                                             "THE CALL HAD ALREADY ENDED when the answer was ready: nobody could speak it. It is in the "
                                             "written chat, with one line under it saying so" if trace.get("after_the_call_ended") else
                                             "the client said this turn on while it was answered: the longer turn is the one answered"
                                             if trace.get("superseded") else
                                             "answered together with what the client added next (one answer)" if trace.get("folded") else
                                             "the answer was ready and NOBODY SPOKE IT: no later call of this conversation took it")}),
            **({"his_side_failed": True, "why": trace.get("why_failed") or "not recorded"} if trace.get("failed") else {}),
        }
        named = {**{"agent: " + k: v for k, v in stages.items()}, "stood in line": parts["stood_in_line_s"],
                 "ready -> handed to the line": parts["answer_ready_to_handed_to_the_line_s"] or 0,
                 "page -> our server": parts["page_words_appeared_to_server_got_the_turn_s"] or 0,
                 "our server -> speech started": parts["handed_to_the_line_to_speech_started_s"] or 0}
        if named:
            top = max(named, key=lambda k: named[k] or 0)
            turn["most_of_the_wait"] = {"part": top, "seconds": named[top]}
        out.append(turn)
    noise = sum(1 for t in turns if t.get("noise"))
    return {"agent": row.get("agent"), "started_at": row.get("started_at"), "seconds": row.get("seconds"),
            # WHAT OUR ENDPOINT RETURNED to every call of the vendor in this call (voice_session.answered), oldest
            # first, and the vendor's conversation ids of its connections (the page's report + the call's end)
            "endpoint_log": list(row.get("llm") or []),
            "vendor_conversations": _conversations(row),
            "quick_lines": sum(1 for t in turns if t.get("quick")),
            "real_turns": len(out), "wordless_turns_given_no_reply": noise,
            "reconnections": [{"at_s": leg.get("at"), "why": leg.get("why")} for leg in row.get("legs") or []],
            "page_marks": len(marks), "turns": out,
            "not_measurable_from_here": ["how long the vendor listened and transcribed before the client's words appeared on the page",
                                         "the vendor's speech synthesis apart from the network"],
            "two_clocks": "parts marked 'page' compare the client's device clock with our server's: a constant second or two is the clocks, not the line"}


def _conversations(row: dict) -> list:
    known = list(row.get("conversations") or [])
    for conv in [row.get("conversation_id")] + [e.get("conv") for e in row.get("llm") or []]:
        if conv and conv != "unknown" and conv not in known:
            known.append(conv)
    return known


def _session_of(conversation: str, recent: list) -> str:
    """Which of the recent calls holds this conversation of the VENDOR ("" = none of them)."""
    for r in recent:
        try:
            if conversation in _conversations(vs._session(r["session"]) or {}):
                return r["session"]
        except Exception:
            continue
    return ""


def latest(client_id=None, session: str = "", conversation: str = "") -> dict:
    """The breakdown of one call: the named one, the one a conversation id of the VENDOR belongs to, or the client's
    (or anyone's) latest ended call. Reads only."""
    conversation = "".join(ch for ch in str(conversation or "") if ch.isalnum() or ch in "_-")[:80]
    if conversation and not session:
        try:
            session = _session_of(conversation, _sessions(client_id, limit=30))
        except Exception:
            session = ""
        if not session:
            out = {"available": False, "why": f"no call in the log holds the conversation {conversation} "
                                              "(calls before 2026-12-12 did not record the vendor's id of each connection)"}
            out["failed_to_start"], out["refused_calls"] = vs.failures(client_id), vs.refusals()
            return out
    out = _latest(client_id, session)
    out["failed_to_start"] = vs.failures(client_id)       # calls that never started, and where (the page's report)
    out["refused_calls"] = vs.refusals()                  # calls of the vendor our endpoint refused (401): no row of their own
    return out


def _latest(client_id=None, session: str = "") -> dict:
    try:
        recent = _sessions(client_id)
    except Exception as e:
        return {"available": False, "why": f"the voice log was not read ({type(e).__name__})"}
    sid = str(session or (recent[0]["session"] if recent else ""))
    if not sid:
        return {"available": False, "why": "no ended call is in the log", "recent": recent}
    try:
        row = vs._session(sid)
    except Exception as e:
        return {"available": False, "why": f"the call's record was not read ({type(e).__name__})", "recent": recent}
    if not row:
        return {"available": False, "why": "this call's record is gone (kept 30 days)", "recent": recent}
    return {"available": True, "session": sid, "recent": recent, "call": breakdown(row)}
