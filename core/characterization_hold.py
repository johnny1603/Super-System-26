"""The deep characterization is a clean conversation and nothing else (the owner, 2026-12-06).

From the moment a client opens "איפיון עמוק" until it is finished, the screen holds the manager's opening and his
questions. No card, no approval request, no offer - from ANY source. It is the client's first real impression of the
system: a sharp professional who did his homework and is getting to know the business, not a queue of things to approve.

ENFORCED IN CODE, at the shared choke points - a prompt rule would only cover the agents that read it:

- `agent_actions.propose`  : a card for a client in the conversation is NOT returned to anyone. An ordinary card is
  still stored (that is the queue: it is simply not shown); work that would start by itself (in-package research, a
  runs-on-ask action) is not started - the request is kept here and made again afterwards.
- `agent_actions.open_cards`: the client's windows list no card while it lasts (the admin sees everything, as always).
- `client_agent.log_communication`: a message WE write into the manager's thread (`dashboard_chat`) - the morning
  briefing, an opening the manager owes, a finished run's line - is kept here and written afterwards. The conversation's
  own turns, and an answer to the client's own message, pass (`passing()`).

THE CONVERSATION'S OWN WORK (the owner, 2026-12-07) = `working(names)`: research that is inside the package and costs
nothing outside STARTS at the opening, so the manager can talk about it while it builds. It is the one exception to
"work that starts by itself is not started", and it changes nothing else: its card is still not shown, its finished
line is still kept until afterwards, and nothing asks the client to decide anything while the conversation lasts.

AFTERWARDS = `release()`: called by the conversation when it ends or the client pauses it ("I have no time"), and by the
first card listing after the hold lapsed. The stored cards are visible again by themselves.

THE HOLD LAPSES after MAX_IDLE_HOURS without a turn: a client who walked away mid-conversation must not have his
account silently frozen (a connection that needs renewing, a production he asked for). It holds again the moment he
continues. Any doubt (state unreadable) = NOT held: this module may hide things for a few minutes, never lose them
and never block the account on its own failure.

Storage: ONE app_settings row per client, `characterization_hold:<id>` = {"messages": [...], "proposals": [...]}.
Cleared with the client (client_deletion, deletion_guard).
"""
import contextvars
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone

SERVICE_NAME = "characterization_hold"
PREFIX = "characterization_hold:"
CHANNEL = "dashboard_chat"          # the manager's thread: where the conversation itself runs
MAX_IDLE_HOURS = 24
MAX_HELD = 40                       # per list; past it the oldest is written to the log and dropped from the queue
EMPTY_MEMO_SECONDS = 600

_passing = contextvars.ContextVar("characterization_hold_passing", default=False)
_working = contextvars.ContextVar("characterization_hold_working", default=frozenset())
_empty = {}                         # client_id -> time we last saw nothing kept (this instance)
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hours_since(stamp) -> float:
    try:
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        return (_now() - then).total_seconds() / 3600
    except Exception:
        return float("inf")


def _state(client_id: int) -> dict:
    from agents import interview_agent
    return interview_agent.state(client_id)


def _finished(client_id: int) -> bool:
    from agents import interview_agent
    return interview_agent.is_completed(client_id)


def active(client_id) -> bool:
    """True while the client is IN the conversation: opened, not finished, not paused, a turn in the last
    MAX_IDLE_HOURS. Never raises; any doubt is False."""
    try:
        client_id = int(client_id)
        st = _state(client_id) or {}
        since = st.get("hold_from") or st.get("opened_at")
        if not since or st.get("paused"):
            return False
        if _hours_since(st.get("last_turn_at") or since) > MAX_IDLE_HOURS:
            return False
        return not _finished(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the conversation's state was not read ({type(e).__name__}) - nothing is held")
        return False


def touch(st: dict) -> dict:
    """Stamps a turn on the conversation's own state (the caller stores it): the hold starts, and is kept alive."""
    stamp = _now().isoformat()
    st.setdefault("hold_from", stamp)
    st["last_turn_at"] = stamp
    return st


@contextmanager
def passing():
    """What is written inside is the conversation itself, or an answer to the client's own message: never held."""
    token = _passing.set(True)
    try:
        yield
    finally:
        _passing.reset(token)


@contextmanager
def working(names):
    """Inside it, the named in-package work is the conversation's own: it starts now instead of being deferred."""
    token = _working.set(frozenset(str(n) for n in names))
    try:
        yield
    finally:
        _working.reset(token)


def own_work(name: str) -> bool:
    return str(name or "") in _working.get()


def holds_message(client_id, channel: str) -> bool:
    return channel == CHANNEL and not _passing.get() and active(client_id)


# ─── The queue ───────────────────────────────────────────────────────────────

def _db():
    from agents.interview_agent import _db as db
    return db()


def _read(client_id: int) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": value,
                                        "updated_at": _now().isoformat()}, on_conflict="key").execute()


def _delete(client_id: int):
    _db().table("app_settings").delete().eq("key", f"{PREFIX}{int(client_id)}").execute()


def _keep(client_id: int, kind: str, item: dict) -> bool:
    client_id = int(client_id)
    try:
        with _lock:
            value = _read(client_id)
            items = [i for i in value.get(kind) or [] if isinstance(i, dict)]
            if any({k: v for k, v in i.items() if k != "at"} == item for i in items):
                return True                                   # the same thing twice is kept once
            items.append({**item, "at": _now().isoformat()})
            for dropped in items[:-MAX_HELD]:
                print(f"[{SERVICE_NAME}] client {client_id}: more than {MAX_HELD} held {kind}; the oldest was let go "
                      f"({str(dropped.get('name') or dropped.get('channel') or '')[:60]})")
            value[kind] = items[-MAX_HELD:]
            _write(client_id, value)
            _empty.pop(client_id, None)
        return True
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: a held {kind[:-1]} could not be kept ({type(e).__name__})")
        return False


def keep_message(client_id, channel: str, content: str) -> dict:
    """A message of ours for the manager's thread, kept until afterwards. {"held": True}; when it could not be
    kept, {} - the caller reads it as not written and its own retry applies."""
    if not str(content or "").strip():
        return {}
    kept = _keep(client_id, "messages", {"channel": channel, "content": str(content)})
    if kept:
        print(f"[{SERVICE_NAME}] client {client_id}: a message for {channel} is held until the characterization ends")
    return {"held": True} if kept else {}


def defer_proposal(client_id, origin: str, persona: str, raw: dict, by_code: bool) -> bool:
    """Work that would start by itself: not started now, asked for again afterwards."""
    return _keep(client_id, "proposals", {"origin": origin, "persona": persona or "general", "name": str(raw.get("name") or ""),
                                          "params": raw.get("params") if isinstance(raw.get("params"), dict) else {},
                                          "by_code": bool(by_code)})


def note_card(client_id, name: str, status):
    print(f"[{SERVICE_NAME}] client {client_id}: card {name} ({status}) is stored and NOT shown until the characterization ends")


def release(client_id) -> dict:
    """Afterwards: the kept messages are written (in the order they came) and the deferred work is asked for again.
    The queue row is removed FIRST, so nothing is ever written twice. {"messages": [text...], "proposals": n}."""
    client_id = int(client_id)
    out = {"messages": [], "proposals": 0}
    try:
        value = _read(client_id)
        if not value:
            _empty[client_id] = time.time()
            return out
        _delete(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the held items were not read ({type(e).__name__}); they stay for the next try")
        return out
    from agents.client_agent import log_communication
    for item in value.get("messages") or []:
        try:
            with passing():
                stored = log_communication(client_id, "outbound", item.get("channel") or CHANNEL, item.get("content") or "")
            if stored:
                out["messages"].append(stored.get("content") or item.get("content") or "")
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: a held message was not written ({type(e).__name__})")
    for item in value.get("proposals") or []:
        try:
            from core import agent_actions
            got = agent_actions.propose(client_id, item.get("origin") or "client_chat", item.get("persona") or "general",
                                        {"name": item.get("name"), "params": item.get("params") or {}},
                                        by_code=bool(item.get("by_code")))
            out["proposals"] += 1 if got.get("card") else 0
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: held work {item.get('name')} was not started ({type(e).__name__})")
    _empty[client_id] = time.time()
    print(f"[{SERVICE_NAME}] client {client_id}: released {len(out['messages'])} messages, {out['proposals']} pieces of work")
    return out


def release_if_lapsed(client_id):
    """The hold ended without the conversation saying so (it lapsed): the first card listing after it writes what
    was kept. One read at most every EMPTY_MEMO_SECONDS per client on this instance."""
    try:
        client_id = int(client_id)
        seen = _empty.get(client_id)
        if seen and time.time() - seen < EMPTY_MEMO_SECONDS:
            return
        release(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the lapsed hold was not released ({type(e).__name__})")
