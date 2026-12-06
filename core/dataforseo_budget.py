"""The DataForSEO spend ceiling: checked BEFORE a request goes out, never after
(2026-12-03, docs/DATAFORSEO.md).

THIS IS NOT A QUOTA. Google refuses when its ceiling is hit; this vendor
spends real money from a prepaid balance. So, unlike core/google_ads_quota:

- IT FAILS CLOSED. A ledger that cannot be read, or a counter that cannot be
  written, means the call is NOT SENT. Nothing paid goes out uncounted.
- A call past a cap raises `NotSent`. It is our own decision and is never
  worded, recorded or reported as the vendor refusing.
- The money is METERED FROM THE VENDOR'S OWN `cost` FIELD on each response,
  never from an estimate. Before the call its price is unknown, so
  `RESERVE_USD` is held against both caps and replaced by the real cost when
  the answer arrives. A call that died without an answer keeps its reserve.

Two layers, both before the request:
1. MONEY (the ledger, app_settings `dataforseo_spend:<day>`): today's measured
   spend + the reserve must fit the client's cap and the global cap.
2. CALLS (core/api_call_counters, atomic): a hard bound that holds even when
   two requests race the ledger's read-modify-write.

THE TWO DAILY CAPS ARE THE OWNER'S (2026-12-03); he asked for them to be
re-proposed once the probe has measured real prices. The balance line is still
a proposal. Changed HERE only.

The day is the server's date (UTC on Cloud Run).
"""
from core.alert_kinds import broken, business  # noqa: F401
import time

SERVICE_NAME = "dataforseo_budget"
# THE OWNER'S NUMBERS (2026-12-03), to be re-proposed once the probe has measured real prices:
PER_CLIENT_PER_DAY_USD = 3.00       # one client's paid calls a day — must comfortably fit ONE full SEO audit (35-40 calls, deep reads)
GLOBAL_PER_DAY_USD = 10.00          # every client and the owner's own probes together, a day — the real guard against a loop
BALANCE_ALERT_USD = 25.00           # PROPOSED: the owner is told once when the account balance drops below this
RESERVE_USD = 0.10                  # held for one call until its real cost is known — our allowance, NOT a price
CLIENT_CALLS_PER_DAY = 60           # the hard bound behind the client's cap
GLOBAL_CALLS_PER_DAY = 300          # the hard bound behind the global cap
BALANCE_READ_SECONDS = 3600         # the (free) balance read happens at most this often
PLATFORM = "dataforseo"                           # api_call_counters: every paid call today
CLIENT_PLATFORM = "dataforseo:{client_id}"        # api_call_counters: one client's paid calls today
LEDGER_KEY = "dataforseo_spend:{day}"             # app_settings: {"usd", "calls", "by_client": {key: usd}}
BALANCE_KEY = "dataforseo_balance"                # app_settings: {"usd", "at", "alerted"}
INTERNAL = "internal"                             # the owner's own probes: no client


class NotSent(RuntimeError):
    """OUR OWN ceiling stopped the call before it went out. `.reason` is one of
    client_cap / global_cap / client_calls / global_calls / ledger_unreadable /
    counter_unwritable. Never the vendor's refusal."""

    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        super().__init__(f"not sent — our own DataForSEO ceiling ({reason}){': ' + detail if detail else ''}")


def day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def owner(client_id) -> str:
    """The ledger key of whoever the call is made for."""
    try:
        return str(int(client_id))
    except (TypeError, ValueError):
        return INTERNAL


def _db():
    from agents.client_agent import _db as db
    return db()


def _read(key: str) -> dict:
    """The stored value, {} when the row does not exist. RAISES when it cannot be read."""
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(key: str, value: dict):
    from datetime import datetime, timezone
    _db().table("app_settings").upsert({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
                                       on_conflict="key").execute()


def _increment(platform: str) -> int:
    from core.api_call_counters import increment_call_counter
    return int(increment_call_counter(platform, window_days=1, day=day()) or 0)


def _alert(text: str):
    try:
        from core.agent_base import agent_alert
        agent_alert(SERVICE_NAME, [text])
    except Exception as e:
        print(f"[{SERVICE_NAME}] alert not sent ({type(e).__name__})")


def _ledger() -> dict:
    value = _read(LEDGER_KEY.format(day=day()))
    by_client = value.get("by_client") if isinstance(value.get("by_client"), dict) else {}
    return {"usd": float(value.get("usd") or 0), "calls": int(value.get("calls") or 0),
            "by_client": {str(k): float(v or 0) for k, v in by_client.items()}}


def _add(who: str, usd: float, calls: int = 0):
    ledger = _ledger()
    ledger["usd"] = round(ledger["usd"] + usd, 6)
    ledger["calls"] += calls
    ledger["by_client"][who] = round(ledger["by_client"].get(who, 0.0) + usd, 6)
    _write(LEDGER_KEY.format(day=day()), ledger)


def reserve(client_id) -> str:
    """Called BEFORE a paid request. Returns the ledger key the reserve was
    held under, or raises NotSent — in which case nothing may go out."""
    who = owner(client_id)
    try:
        ledger = _ledger()
    except Exception as e:
        raise NotSent("ledger_unreadable", type(e).__name__)
    if ledger["usd"] + RESERVE_USD > GLOBAL_PER_DAY_USD:
        raise NotSent("global_cap", f"${ledger['usd']:.4f} of ${GLOBAL_PER_DAY_USD:.2f} used today by everyone")
    spent = ledger["by_client"].get(who, 0.0)
    if who != INTERNAL and spent + RESERVE_USD > PER_CLIENT_PER_DAY_USD:
        raise NotSent("client_cap", f"client {who}: ${spent:.4f} of ${PER_CLIENT_PER_DAY_USD:.2f} used today")
    total = _increment(PLATFORM)
    if total <= 0:
        raise NotSent("counter_unwritable")
    if total > GLOBAL_CALLS_PER_DAY:
        raise NotSent("global_calls", f"{total - 1} of {GLOBAL_CALLS_PER_DAY} calls today")
    if who != INTERNAL:
        own = _increment(CLIENT_PLATFORM.format(client_id=who))
        if own <= 0:
            raise NotSent("counter_unwritable")
        if own > CLIENT_CALLS_PER_DAY:
            raise NotSent("client_calls", f"client {who}: {own - 1} of {CLIENT_CALLS_PER_DAY} calls today")
    try:
        _add(who, RESERVE_USD, calls=1)
    except Exception as e:
        raise NotSent("ledger_unreadable", type(e).__name__)
    return who


def settle(who: str, cost, what: str = ""):
    """Called AFTER the request with the vendor's own `cost` (None = no answer
    came back: the reserve stays, on the safe side). Never raises."""
    if cost is None:
        print(f"[{SERVICE_NAME}] {what}: no cost came back — the ${RESERVE_USD:.2f} reserve stays counted")
        return
    try:
        cost = max(0.0, float(cost))
    except (TypeError, ValueError):
        return
    try:
        _add(who, cost - RESERVE_USD)
    except Exception as e:
        _alert(f"DataForSEO: a call ({what}) cost ${cost:.4f} and the ledger could not be updated ({type(e).__name__}) — "
               f"the ${RESERVE_USD:.2f} reserve stays counted in its place")
    if cost > RESERVE_USD:
        _alert(f"DataForSEO: one call ({what}, for {who}) cost ${cost:.4f} — more than the ${RESERVE_USD:.2f} we hold per call. "
               f"The ledger carries the real cost; the reserve needs raising in core/dataforseo_budget.")
    _record_cost(who, cost, what)


def unexpected(who: str, cost, what: str):
    """A call we treat as free (the sandbox, the two unbilled reads) came back
    with a cost: counted and said. Never raises."""
    try:
        cost = float(cost or 0)
    except (TypeError, ValueError):
        return
    if cost <= 0:
        return
    try:
        _add(who, cost, calls=1)
    except Exception as e:
        print(f"[{SERVICE_NAME}] unexpected cost not recorded ({type(e).__name__})")
    _alert(f"DataForSEO: a call we treat as free ({what}) was charged ${cost:.4f}")
    _record_cost(who, cost, what)


def _record_cost(who: str, cost: float, what: str):
    try:
        from core import cost_tracker
        cost_tracker.record_cost("seo_data", cost * cost_tracker.USD_TO_ILS, cost_tracker.INTERNAL if who == INTERNAL else int(who),
                                 details={"call": str(what)[:80], "source": "the response's own cost field"}, usd=cost,
                                 cost_category="seo")
    except Exception as e:
        print(f"[{SERVICE_NAME}] cost row not written ({type(e).__name__})")


def status() -> dict:
    """Today's spend against the caps. `known` False = the ledger could not be
    read (and no paid call can go out)."""
    out = {"day": day(), "per_client_per_day_usd": PER_CLIENT_PER_DAY_USD, "global_per_day_usd": GLOBAL_PER_DAY_USD,
           "reserve_usd": RESERVE_USD, "balance_alert_usd": BALANCE_ALERT_USD,
           "client_calls_per_day": CLIENT_CALLS_PER_DAY, "global_calls_per_day": GLOBAL_CALLS_PER_DAY,
           "numbers": "the owner's daily caps (2026-12-03), to be re-proposed after measured prices; our own guard, not the vendor's limit",
           "source": "measured from each response's own cost field; a call with no answer counts as the reserve"}
    try:
        ledger = _ledger()
        out.update(known=True, used_usd=ledger["usd"], calls=ledger["calls"], by_client=ledger["by_client"],
                   remaining_usd=round(max(0.0, GLOBAL_PER_DAY_USD - ledger["usd"]), 6))
    except Exception as e:
        print(f"[{SERVICE_NAME}] ledger unreadable ({type(e).__name__})")
        out.update(known=False, used_usd=None, calls=None, by_client=None, remaining_usd=None)
    try:
        out["balance"] = _read(BALANCE_KEY) or None
    except Exception:
        out["balance"] = None
    return out


def balance_due(now: float = None) -> bool:
    """Is it time for the free balance read? True also when the last one is unreadable."""
    try:
        last = float((_read(BALANCE_KEY) or {}).get("read_at") or 0)
    except Exception:
        return True
    return (now or time.time()) - last >= BALANCE_READ_SECONDS


def note_balance(usd, now: float = None) -> dict:
    """Store the balance the vendor reported. ONE alert when it drops below
    BALANCE_ALERT_USD; the next one only after it was above again. Never raises."""
    try:
        usd = float(usd)
    except (TypeError, ValueError):
        return {}
    try:
        from datetime import datetime, timezone
        before = _read(BALANCE_KEY) or {}
        low = usd < BALANCE_ALERT_USD
        value = {"usd": usd, "at": datetime.now(timezone.utc).isoformat(), "read_at": now or time.time(),
                 "alerted": bool(before.get("alerted")) and low}
        if low and not value["alerted"]:
            _alert(business(f"DataForSEO balance is ${usd:.2f} — below the ${BALANCE_ALERT_USD:.2f} line. Paid calls stop by themselves "
                   f"when it reaches zero; top it up in the DataForSEO account."))
            value["alerted"] = True
        _write(BALANCE_KEY, value)
        return value
    except Exception as e:
        print(f"[{SERVICE_NAME}] balance not stored ({type(e).__name__})")
        return {}
