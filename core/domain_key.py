"""Which trade and place a client belongs to (docs/DOMAIN-LAYER.md).

The CLIENT side of the domain layer. This module reads the client (to propose
a key, and to hand the agents their trade's file); it never writes a shared
domain file — only core/domain_research does, through `domain_file.admit`, and
it is given the approved key and nothing else about the client.

A key is trade x country (x city). A wrong key leaks nothing, but it shares
the wrong knowledge, so while clients are few the OWNER approves each one.
That is a SETTING (`auto_approve_key`, off), not a design: once the taxonomy
has settled it is switched to automatic from the admin page, no code change.

Stores: `domain_key:<client_id>` (cleared with the client) and the one global
`domain_settings` row.
"""
from core.alert_kinds import broken, business  # noqa: F401
import re
from datetime import datetime, timezone

from core import domain_file

SERVICE_NAME = "domain_key"
PREFIX = "domain_key:"
SETTINGS_KEY = "domain_settings"
PROPOSE_PER_SWEEP = 2

PROPOSE_SYSTEM = """You file a small business under its TRADE and PLACE, so knowledge about the trade can be reused.
Return ONE JSON object and nothing else:
{"domain": "<trade slug>", "label": "<trade in English, 2-4 words>", "country": "<ISO 3166-1 alpha-2>",
 "city": "<city or region slug, or empty>", "city_label": "<city or region name in English, or empty>"}

Rules:
- "domain" is lowercase a-z, 0-9 and underscores, 2-40 characters, naming the trade as a customer would
  recognise it (carpentry, family_law, anime_merchandise_store). Broad enough that a competitor would
  share it, narrow enough that buyers behave alike. Never the business's own name.
- If one of `existing_domains` is the same trade, return it EXACTLY instead of a new spelling.
- "city" is where the customers are, when the business serves one city or region. A business that sells
  nationwide or online gets an empty city. Never guess a city that is not stated.
- Total output under 60 words.
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ─── Doors (patched in tests) ────────────────────────────────────────────────

def _db():
    from agents.client_agent import _db as db
    return db()


def _read(key: str) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(key: str, value: dict):
    _db().table("app_settings").upsert({"key": key, "value": value, "updated_at": _now().isoformat()},
                                       on_conflict="key").execute()


def _clients_with_brief() -> list:
    from core import brand_brief
    rows = _db().table("app_settings").select("key").like("key", f"{brand_brief.PREFIX}%").limit(2000).execute().data or []
    out = []
    for row in rows:
        try:
            out.append(int(str(row["key"])[len(brand_brief.PREFIX):]))
        except ValueError:
            pass
    return sorted(out)


def _business(client_id: int) -> dict:
    from agents.seo_agent import _business_context
    context = _business_context(client_id)
    answers = context.get("sales_chat_answers") or {}
    return {"name": context.get("name", ""), "business_summary": str(context.get("business_summary") or "")[:1200],
            "what_they_told_us": {k: str(v)[:200] for k, v in list(answers.items())[:14]
                                  if not re.search(r"revenue|profit|financ|income|budget|email|phone", str(k), re.I)}}


def _ask_model(client_id: int, payload: dict) -> dict:
    import json
    from core.claude_json import safe_claude_json_call
    # the default (deliverable) model: a wrong trade shares the wrong knowledge, and this runs once per client
    return safe_claude_json_call(PROPOSE_SYSTEM, json.dumps(payload, ensure_ascii=False), max_tokens=300,
                                 client_id=client_id, cost_category="claude_domain_key")


def _alert(lines: list):
    from core.agent_base import agent_alert
    agent_alert(SERVICE_NAME, lines)


def _competitor_research_date(client_id: int) -> str:
    from core import competitor_research
    dates = [str(competitor_research.latest(client_id, lens).get("researched_at") or "") for lens in ("ads", "media", "website")]
    return max(dates)[:10] if any(dates) else ""


# ─── Settings ────────────────────────────────────────────────────────────────

def settings() -> dict:
    try:
        return {"auto_approve_key": _read(SETTINGS_KEY).get("auto_approve_key") is True}
    except Exception as e:
        print(f"[{SERVICE_NAME}] settings unreadable ({type(e).__name__}) — the owner approves")
        return {"auto_approve_key": False}


def set_auto_approve(on: bool) -> dict:
    _write(SETTINGS_KEY, {"auto_approve_key": bool(on), "changed_at": _now().isoformat()})
    return settings()


# ─── The key ─────────────────────────────────────────────────────────────────

def _clean(raw: dict) -> dict:
    slug = lambda v: re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", str(v or "").strip().lower())).strip("_")[:40]
    words = lambda v, n: " ".join(str(v or "").split())[:n]
    key = {"domain": slug(raw.get("domain")), "label": words(raw.get("label"), 60),
           "country": str(raw.get("country") or "IL").strip().upper()[:2] or "IL",
           "city": slug(raw.get("city")), "city_label": words(raw.get("city_label"), 40)}
    domain_file.check_key(key["domain"], key["country"], key["city"])
    key["label"] = key["label"] or key["domain"].replace("_", " ")
    key["city_label"] = key["city_label"] or key["city"].replace("_", " ")
    return key


def record(client_id: int) -> dict:
    return _read(f"{PREFIX}{int(client_id)}")


def of(client_id: int) -> dict:
    """The APPROVED key, or {} — a proposed key is used by nothing."""
    try:
        rec = record(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: key unreadable ({type(e).__name__})")
        return {}
    return rec["key"] if rec.get("status") == "approved" and isinstance(rec.get("key"), dict) else {}


def propose(client_id: int) -> dict:
    """One small model call: the trade and place this business belongs to.
    Stored as PROPOSED (used by nothing) unless the automatic setting is on.
    An approved key is never replaced by a proposal."""
    rec = record(client_id)
    if rec.get("status") == "approved":
        return rec
    raw = _ask_model(client_id, {"business": _business(client_id), "existing_domains": domain_file.domains()})
    key = _clean(raw if isinstance(raw, dict) else {})
    rec = {"status": "proposed", "key": key, "proposed_at": _now().isoformat()}
    _write(f"{PREFIX}{int(client_id)}", rec)
    if settings()["auto_approve_key"]:
        return approve(client_id, key, by="auto")
    return rec


def approve(client_id: int, key: dict, by: str = "owner") -> dict:
    """The owner's (or, with the setting on, the system's) yes to a key —
    as proposed or corrected. Recorded with who approved."""
    rec = record(client_id)
    rec.update(status="approved", key=_clean(key), approved_at=_now().isoformat(), approved_by=str(by)[:40])
    _write(f"{PREFIX}{int(client_id)}", rec)
    return rec


def research(client_id: int, force: bool = False) -> dict:
    """Day-one research for this client's APPROVED key. The research module is
    handed the key and whose cost row to write — nothing else about the client."""
    key = of(client_id)
    if not key:
        return {"researched": False, "reason": "no_approved_key"}
    from core import domain_research
    return domain_research.day_one(key["domain"], key["label"], key["country"], key["city"], key["city_label"],
                                   cost_client_id=client_id, force=force)


def propose_due() -> dict:
    """Rides the intake sweep: clients with a brief and no key yet get ONE
    proposal each (a few per sweep) and the owner is told once. With the
    automatic setting on, one approved key per sweep is also researched.
    Never raises."""
    proposed, errors = [], 0
    try:
        clients = _clients_with_brief()
    except Exception as e:
        return {"error": type(e).__name__}
    for client_id in clients:
        if len(proposed) >= PROPOSE_PER_SWEEP:
            break
        try:
            if record(client_id):
                continue
            rec = propose(client_id)
            proposed.append(client_id)
            key = rec["key"]
            where = key["domain"] + " / " + key["country"] + (" / " + key["city"] if key["city"] else "")
            if rec["status"] == "approved":
                research(client_id)
                _alert([business(f"client {client_id}: filed automatically under {where} (domain layer, automatic setting on).")])
            else:
                _alert([business(f"client {client_id}: proposed trade and place {where}. Nothing uses it until you approve or "
                        f"correct it on /admin/connections/ (the domain layer card).")])
        except Exception as e:
            errors += 1
            print(f"[{SERVICE_NAME}] client {client_id}: key not proposed ({type(e).__name__})")
            try:      # an empty record stops a failing client from being retried every sweep; the admin card proposes again
                _write(f"{PREFIX}{int(client_id)}", {"status": "failed", "failed_at": _now().isoformat()})
            except Exception:
                pass
    return {"proposed": proposed, "errors": errors}


# ─── What the agents get ─────────────────────────────────────────────────────

def block(client_id: int, internal: bool = False) -> dict:
    """The client's trade file for an agent's data; {} when no key is approved
    or nothing is readable. `internal=True` adds the internal-only lines and
    is for prompts whose output is not a conversation with the client."""
    key = of(client_id)
    if not key:
        return {}
    try:
        out = domain_file.for_agents(key["domain"], key["country"], key["city"], internal=internal)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: domain file unreadable ({type(e).__name__})")
        return {}
    out["trade"] = key["label"]
    try:
        seen = _competitor_research_date(client_id)
    except Exception:
        seen = ""
    out["competitors"] = (f"answered by this client's own competitor research (last {seen}), not by this file"
                          if seen else "not researched yet for this client")
    return out


def admin_view(client_id: int) -> dict:
    rec = record(client_id)
    key = rec.get("key") if isinstance(rec.get("key"), dict) else {}
    file = None
    if key:
        try:
            file = domain_file.view(key["domain"], key["country"], key["city"])
        except Exception as e:
            file = {"error": type(e).__name__}
    return {"client_id": int(client_id), "record": rec, "settings": settings(), "existing_domains": domain_file.domains(),
            "file": file, "competitor_research_date": _attempt_date(client_id)}


def _attempt_date(client_id: int) -> str:
    try:
        return _competitor_research_date(client_id)
    except Exception:
        return ""
