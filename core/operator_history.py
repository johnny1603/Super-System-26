"""What the operator did, when, and with whom (the owner, 2026-12-12) - READ ONLY.

The owner could not SEE the operator's work: the only way to learn what he had fixed was to ask him. Every piece
was already recorded, each in its own place; this module lays them on one time line and stores nothing:

- work requests addressed to him (core/work_requests): which AGENT asked, for which client, how it ended;
- what is still in his queue, not yet worked (core/technical_escalation);
- his code changes (core/operator_changes): proposed in the owner's chat, or on an agent's request;
- every action he ran or the owner tapped (core/operator_actions' audit);
- the reports he saved, and what he wrote to the owner after working unattended (operator_messages).

Each line says WITH WHOM he was dealing: "owner" (the owner's own chat), "agent" (+ which one), or "system" (an alert
that reached him with no agent behind it). A source that cannot be read is NAMED in `unread` - never shown as an
empty history. Admin only (the route); nothing here writes, and nothing here reaches a client.
"""
import re

SERVICE_NAME = "operator_history"
LIMIT_DEFAULT, LIMIT_MAX = 150, 400
TEXT_MAX = 400
_AUDIT = re.compile(r"^(?P<event>.+?) by (?P<who>.+?) at (?P<ts>\S+)(?: — (?P<detail>.*))?$", re.S)
_REQUEST = re.compile(r"\[(?P<agent>[a-z_]+) -> request (?P<id>[A-Za-z0-9_\-]+)\]")


def _clip(value, limit: int = TEXT_MAX) -> str:
    return " ".join(str(value or "").split())[:limit]


def _whom_of_audit(who: str) -> tuple:
    who = (who or "").lower()
    if "agent request" in who:
        return "agent", ""
    if who.strip() in ("operator", "system", "scheduler", "sweep"):
        return "system", ""
    return "owner", ""


def _requests(unread: list) -> list:
    try:
        from core import work_requests
        rows = [r for r in work_requests.listing(None, 500) if r.get("receiver") == "itzik"]
    except Exception as e:
        unread.append(f"requests ({type(e).__name__})")
        return []
    out = []
    for r in rows:
        params = r.get("params") if isinstance(r.get("params"), dict) else {}
        result = r.get("result") if isinstance(r.get("result"), dict) else {}
        what = str(params.get("what") or r.get("why") or "")
        system = what.startswith("[UNCLASSIFIED ALERT]") or "[direct:" in what[:60]
        out.append({
            "at": r.get("at"), "kind": "request", "with": "system" if system else "agent",
            "agent": "" if system else str(r.get("requester") or ""), "client_id": r.get("client_id") or None,
            "title": _clip(what, 220), "status": str(r.get("status") or ""),
            "detail": _clip(result.get("answer") or result.get("code_change") or result.get("note")
                            or r.get("refusal") or result.get("state") or ""),
            "closed_at": r.get("closed_at"), "ref": str(r.get("id") or ""),
            "change_id": result.get("change_id")})
    return out


def _queued(unread: list) -> list:
    try:
        from core import technical_escalation
        queue = (technical_escalation._read() or {}).get("queue") or []
    except Exception as e:
        unread.append(f"queue ({type(e).__name__})")
        return []
    return [{"at": q.get("at"), "kind": "queued", "with": "system" if q.get("unclassified") else "agent",
             "agent": "" if q.get("unclassified") else str(q.get("agent") or ""), "client_id": q.get("client_id") or None,
             "title": _clip(q.get("what"), 220), "status": "queued", "detail": "", "ref": str(q.get("request_id") or "")}
            for q in queue if isinstance(q, dict)]


def _changes(unread: list) -> list:
    try:
        from core import operator_changes
        rows = [operator_changes.public(c) for c in operator_changes.recent(40)]
    except Exception as e:
        unread.append(f"code changes ({type(e).__name__})")
        return []
    return [{"at": c.get("created_at"), "kind": "change", "with": "agent" if c.get("autonomous") else "owner",
             "agent": "", "client_id": None, "title": _clip(c.get("title"), 220), "status": str(c.get("status") or ""),
             "detail": _clip(c.get("what_he") or c.get("closed_reason") or c.get("error") or ""),
             "closed_at": c.get("updated_at"), "ref": str(c.get("id") or ""), "pr_url": c.get("pr_url") or ""}
            for c in rows]


def _actions(unread: list) -> list:
    try:
        from core import operator_actions
        rows = operator_actions.recent_audit(120)
    except Exception as e:
        unread.append(f"actions ({type(e).__name__})")
        return []
    out = []
    for r in rows:
        entry = str(r.get("entry") or "")
        m = _AUDIT.match(entry)
        event, who, detail = (m.group("event"), m.group("who"), m.group("detail") or "") if m else (entry, "", "")
        whom, _ = _whom_of_audit(who)
        client = re.search(r"client[_ ]?(?:id)?['\"]?[:= ]+(\d+)", detail)
        out.append({"at": r.get("at"), "kind": "action", "with": whom, "agent": "",
                    "client_id": int(client.group(1)) if client else None, "title": _clip(event, 220),
                    "status": "done", "detail": _clip(detail), "ref": "", "by": _clip(who, 80)})
    return out


def _messages(unread: list) -> list:
    """His saved reports, and what he wrote to the owner after working on an agent's request."""
    try:
        from core import operator_agent
        rows = (operator_agent._db().table(operator_agent.TABLE)
                .select("id, created_at, kind, content, meta, client_id").eq("role", "operator")
                .order("id", desc=True).limit(400).execute().data or [])
    except Exception as e:
        unread.append(f"reports ({type(e).__name__})")
        return []
    out = []
    for r in rows:
        meta = r.get("meta") if isinstance(r.get("meta"), dict) else {}
        autonomous = bool(meta.get("autonomous"))
        if r.get("kind") != "report" and not autonomous:
            continue
        text = str(r.get("content") or "")
        m = _REQUEST.search(text)
        report = meta.get("report") if isinstance(meta.get("report"), dict) else {}
        out.append({"at": r.get("created_at"), "kind": "report", "with": "agent" if autonomous else "owner",
                    "agent": m.group("agent") if m else "", "client_id": r.get("client_id") or None,
                    "title": _clip(report.get("title") or text.split("\n", 1)[0], 220), "status": "written",
                    "detail": _clip(report.get("summary_he") or text), "ref": str(m.group("id") if m else r.get("id") or "")})
    return out


def view(limit: int = LIMIT_DEFAULT, whom: str = "", client_id=None) -> dict:
    """{"items": newest first, "counts": {...}, "unread": [sources that could not be read]}. Never raises."""
    unread, items = [], []
    for source in (_queued, _requests, _changes, _actions, _messages):
        try:
            items.extend(source(unread))
        except Exception as e:
            unread.append(f"{source.__name__.strip('_')} ({type(e).__name__})")
    counts = {"all": len(items), "owner": 0, "agent": 0, "system": 0,
              "open": sum(1 for i in items if i.get("status") in ("queued", "waiting"))}
    for i in items:
        counts[i["with"]] = counts.get(i["with"], 0) + 1
    if whom in ("owner", "agent", "system"):
        items = [i for i in items if i["with"] == whom]
    if client_id not in (None, ""):
        try:
            items = [i for i in items if int(i.get("client_id") or 0) == int(client_id)]
        except (TypeError, ValueError):
            pass
    items.sort(key=lambda i: str(i.get("at") or ""), reverse=True)
    return {"items": items[:max(1, min(int(limit or LIMIT_DEFAULT), LIMIT_MAX))], "counts": counts, "unread": unread}


# ─── What is ALREADY connected (2026-12-12) ──────────────────────────────────
# The operator told the owner he would have to choose a new music vendor, open an account and pay for it - while the
# key of a vendor that makes music was already stored and read by the service, and the code that calls it was already
# written. Before he recommends ANY new vendor, account or purchase, he reads this.
# Each row: what the system can do with it, the env name the running service reads (a NAME - the value is never read
# into the answer, only whether one is there), and the code that uses it. "set" is about THIS running instance.
CONNECTED = (
    ("music, songs, jingles, sound effects, narration voices, a voice designed for a character",
     "ELEVENLABS_MEDIA_KEY", "core/production_house.py (music / sound / voice / character_voice); the client's card "
     "create_music (core/music_actions.py); other agents ask through work_requests kind lior/music"),
    ("voice conversation with the agents and read-aloud", "ELEVENLABS_AGENTS_KEY", "core/voice_agents.py, core/voice_session.py"),
    ("images of uallak's own agents as characters (poses)", "HIGGSFIELD_AGENTS_KEY", "core/agent_characters.py"),
    ("images and video for a client's content", "",
     "PER CLIENT: the client's own key in client_accounts (platform higgsfield) - read client_state for one client"),
    ("the chat models, every agent", "ANTHROPIC_API_KEY", "core/claude_json.py"),
    ("public video search for niche research", "YOUTUBE_DATA_API_KEY", "core/youtube_service.py search_videos"),
    ("Google reviews and business lookups", "GOOGLE_PLACES_API_KEY", "core/places_service.py, core/google_reviews.py"),
    ("Drive: media folders, archive", "GOOGLE_SERVICE_ACCOUNT_JSON", "core/drive_service.py"),
    ("new WordPress sites", "INSTAWP_API_KEY", "core/instawp_service.py"),
    ("WhatsApp messages to clients", "GREEN_API_TOKEN", "the engagement agent's WhatsApp channel"),
    ("certificates for clients' landing-page domains", "CLOUDFLARE_API_TOKEN", "core/landing_domains.py"),
    ("a public authority score in the SEO report", "OPEN_PAGERANK_API_KEY", "core/open_pagerank.py"),
    ("Google sign-in and the Google connections (Ads, YouTube, Tag Manager)", "GOOGLE_OAUTH_CLIENT_ID", "core/google_scopes.py"),
    ("Meta connections", "META_APP_ID", "core/meta_service.py"),
    ("TikTok connections", "TIKTOK_CLIENT_KEY", "core/tiktok_service.py"),
)


def connected() -> dict:
    """What the system already has, by capability. Names and set / not set only - never a value."""
    import os
    rows = []
    for does, env, where in CONNECTED:
        row = {"does": does, "used_by": where}
        if env:
            row["key_name"] = env
            row["state"] = "set" if (os.environ.get(env) or "").strip() else "not set on this instance"
        rows.append(row)
    kinds = {}
    try:
        from core import work_requests
        kinds = work_requests.domains()
    except Exception as e:
        kinds = {"unread": type(e).__name__}
    return {"connected": rows, "what_each_agent_does_on_request": kinds,
            "note": "A key that is set says the key is there, not that the vendor's plan covers a product or that a "
                    "call works: that is known only by a real call and its answer. Code marked NEVER RUN LIVE has not "
                    "been proven. Check here BEFORE recommending a new vendor, account or payment."}


# ─── What he can read about his OWN desk (operator_agent tools) ──────────────

def desk(client_id=None) -> dict:
    """Requests addressed to him, his queue, and what agents still owe clients because of a gap. The operator was
    asked "did a request from Lior reach you?" and had no way to look (2026-12-12)."""
    unread = []
    requests = _requests(unread)
    queue = _queued(unread)
    owed = []
    try:
        from core import no_wall
        ids = [int(client_id)] if client_id not in (None, "") else no_wall.clients_with_items()
        for cid in ids[:60]:
            for item in no_wall._read(cid):
                if item.get("status") in ("owed", "not_opened"):
                    owed.append({"client_id": cid, **{k: item.get(k) for k in
                                 ("persona", "question", "gap", "at", "status", "request_id", "why") if item.get(k)}})
    except Exception as e:
        unread.append(f"owed answers ({type(e).__name__})")
    if client_id not in (None, ""):
        try:
            cid = int(client_id)
            requests = [r for r in requests if int(r.get("client_id") or 0) == cid]
            queue = [q for q in queue if int(q.get("client_id") or 0) == cid]
        except (TypeError, ValueError):
            pass
    return {"queue_not_worked_yet": queue[:40], "requests_to_you": requests[:40], "owed_to_clients": owed[:40],
            "unread": unread,
            "note": "capability_gap ALERTS never enter this queue by themselves; a gap reaches you only as a request "
                    "here. An owed answer with status not_opened has NO request behind it: nobody is working on it."}
