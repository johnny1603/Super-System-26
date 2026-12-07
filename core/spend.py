"""WHAT WAS SPENT, AND ON WHAT - one record, one unit, two readers (the owner, 2026-12-07).

THE RECORD is the table `client_costs` (core/cost_tracker.record_cost): every model call, every voice conversation,
every read-aloud, every generation on our account writes ONE row there. Nothing here keeps a second copy.

THE UNIT. A uallak credit is OUR OWN unit, defined in money. Every row converts to USD FIRST:
    a model run              its tokens at the model's own rate (already on the row, core/cost_tracker)
    voice (talk, read-aloud) the vendor's own money figure when it gave one; else its units x `voice_usd_per_credit`
    media on our account     the vendor's units x `media_usd_per_credit`
and only then USD -> uallak credits at ONE rate the owner sets, `usd_per_uallak_credit`.
A VENDOR'S UNITS ARE NEVER SHOWN, NEVER REACH A CLIENT AND ARE NEVER ADDED TO EACH OTHER. They are read from a row
for one purpose: to be multiplied by that vendor's rate.

WHAT IS NEVER GUESSED:
  - a row whose vendor returned no amount and whose vendor rate is not set has NO MONEY FIGURE: it is counted as
    such and adds nothing - never zero-as-a-price;
  - with `usd_per_uallak_credit` not set there are no credits at all: the owner sees money, the client is told the
    count is not available yet - never zero;
  - work done on the CLIENT's own key is the client's cost with that vendor, not ours: listed, never converted.

  THE OWNER'S PAGE  `admin()` - per client and per kind: how much of it, money, uallak credits.
  THE CLIENT'S PAGE `core/governance.credits()` - uallak credits only, never a currency, no vendor name.
Both go through `kind_of` and `row_money` and `to_credits`, so the two pages cannot disagree.
"""
from datetime import datetime, timezone

SERVICE_NAME = "spend"
UNIT_SETTING = "usd_per_uallak_credit"        # what ONE uallak credit is worth, in USD. 0 = not set
VENDOR_RATE_SETTINGS = {"voice": "voice_usd_per_credit", "media": "media_usd_per_credit"}   # USD per ONE unit of that vendor

KINDS = ("voice_talk", "read_aloud", "media_image", "media_video", "media_other", "model_chat", "model_content",
         "model_seo", "model_research", "model_proposal", "model_other", "other")
OWNER_WORDS = {
    "voice_talk": "שיחה קולית עם סוכן", "read_aloud": "הקראת הודעה בקול", "media_image": "יצירת תמונות",
    "media_video": "יצירת וידאו", "media_other": "מדיה אחרת (מוזיקה, קול, דמות)", "model_chat": "ריצות מודל - צ'אט",
    "model_content": "ריצות מודל - תוכן, אתר וקמפיינים", "model_seo": "ריצות מודל - אורגני", "model_research": "ריצות מודל - מחקר",
    "model_proposal": "ריצות מודל - הצעות", "model_other": "ריצות מודל - אחר", "other": "אחר",
}


def _positive(value):
    try:
        value = float(value or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def rates() -> dict:
    """{"unit", "voice", "media"}: each a positive number the owner typed, or None = not set. Never a default."""
    out = {"unit": None, "voice": None, "media": None}
    try:
        from core import admin_service
        read = lambda key: _positive(admin_service.get_setting(key, 0))
        out["unit"] = read(UNIT_SETTING)
        for vendor, key in VENDOR_RATE_SETTINGS.items():
            out[vendor] = read(key)
    except Exception as e:
        print(f"[{SERVICE_NAME}] the rates were not read ({type(e).__name__})")
    return out


def _is_model(details: dict) -> bool:
    return any(k in details for k in ("input_tokens", "output_tokens"))


def kind_of(category, details) -> str:
    """What a cost row WAS, from the row itself. The one definition both pages sort with."""
    category, details = str(category or ""), details if isinstance(details, dict) else {}
    if category == "voice_conversation":
        return "voice_talk"
    if category == "voice_read_aloud":
        return "read_aloud"
    if not _is_model(details) and (category == "client_paid_media_estimate" or details.get("kind") or details.get("cost_category") == "voice"
                                   or any(w in category for w in ("media", "avatar", "music", "narration", "voice"))):
        made = str(details.get("kind") or "").lower()
        return "media_image" if "image" in made else "media_video" if "video" in made else "media_other"
    if _is_model(details):
        from core import cost_tracker
        bucket = details.get("cost_category") or cost_tracker.meter_category(category, details.get("action", ""))
        return "model_" + bucket if "model_" + str(bucket) in KINDS else "model_other"
    return "other"


def vendor_of(category, details) -> str:
    """Whose units a row carries: "voice" | "media" | "" (a model run carries none)."""
    category, details = str(category or ""), details if isinstance(details, dict) else {}
    if _is_model(details):
        return ""
    return "voice" if category.startswith("voice") or details.get("cost_category") == "voice" else "media"


def _vendor_units(details: dict):
    return _positive(details.get("vendor_credits")) or _positive(details.get("credits"))


def row_money(category, details, amount, rate: dict) -> tuple:
    """(usd, basis). basis: "measured" (the figure on the row) | "vendor_rate" (the vendor's units x the owner's rate)
    | "no_money_figure" (usd None: the vendor gave no amount and no rate is set) | "client_paid" (usd None: not ours)."""
    details = details if isinstance(details, dict) else {}
    if details.get("payer") == "client":
        return None, "client_paid"
    try:
        usd = float(details["usd"] or 0) if "usd" in details else float(amount or 0) / 3.40
    except (TypeError, ValueError):
        usd = 0.0
    if _is_model(details):
        return usd, "measured"
    units = _vendor_units(details)
    if details.get("usd_known") is False or (usd <= 0 and units):
        vendor_rate = (rate or {}).get(vendor_of(category, details))
        return (round(units * vendor_rate, 6), "vendor_rate") if units and vendor_rate else (None, "no_money_figure")
    return usd, "measured"


def to_credits(usd, rate: dict):
    """USD -> uallak credits, or None when the owner has not set what a credit is worth."""
    unit = (rate or {}).get("unit")
    return None if usd is None or not unit else float(usd) / unit


def vendor_units_to_credits(vendor: str, units, rate: dict = None):
    """A vendor's units -> uallak credits (for an estimate before work starts), or None when a rate is missing."""
    rate = rate if rate is not None else rates()
    units, vendor_rate = _positive(units), (rate or {}).get(vendor)
    if units is None or not vendor_rate:
        return None
    return to_credits(units * vendor_rate, rate)


def _month_start(month: str = "") -> tuple:
    now = datetime.now(timezone.utc)
    try:
        y, m = (int(x) for x in month.split("-")) if month else (now.year, now.month)
        start = datetime(y, m, 1, tzinfo=timezone.utc)
    except Exception:
        start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1, tzinfo=timezone.utc)
    return start, end


def _rows(since: str, until: str) -> list:
    from core import cost_tracker
    cols = "client_id, category, amount, details, created_at"
    q = lambda c: (cost_tracker._db().table("client_costs").select(c).gte("created_at", since).lt("created_at", until)
                   .limit(50000).execute().data or [])
    try:
        return q(cols + ", cost_category, attribution")
    except Exception:
        return q(cols)                                    # before the attribution migration


def _owner(row: dict) -> str:
    details = row.get("details") or {}
    attribution = row.get("attribution") or details.get("attribution") or ""
    if row.get("client_id"):
        return str(row["client_id"])
    return ("internal" if attribution == "internal" else "deleted_client" if attribution == "deleted_client" or details.get("deleted_client")
            else "lead" if attribution == "lead" or details.get("lead_id") else "unattributed")


def summarize(rows: list, rate: dict) -> dict:
    """Cost rows -> {owner: {"lines": [...], totals}}: money first, then uallak credits (None while the unit is not set)."""
    out = {}
    for row in rows:
        details = row.get("details") if isinstance(row.get("details"), dict) else {}
        if row.get("cost_category") and "cost_category" not in details:
            details = {**details, "cost_category": row["cost_category"]}
        kind = kind_of(row.get("category"), details)
        usd, basis = row_money(row.get("category"), details, row.get("amount"), rate)
        line = out.setdefault(_owner(row), {}).setdefault(kind, {
            "rows": 0, "usd": 0.0, "usd_from_vendor_rate": 0.0, "rows_with_no_money_figure": 0, "rows_paid_by_the_client": 0,
            "seconds": 0.0, "characters": 0, "tokens_in": 0, "tokens_out": 0, "web_searches": 0})
        line["rows"] += 1
        if basis == "client_paid":
            line["rows_paid_by_the_client"] += 1
        elif basis == "no_money_figure":
            line["rows_with_no_money_figure"] += 1
        else:
            line["usd"] += usd
            if basis == "vendor_rate":
                line["usd_from_vendor_rate"] += usd
        for key, source in (("seconds", "seconds"), ("characters", "chars"), ("tokens_in", "input_tokens"),
                            ("tokens_out", "output_tokens"), ("web_searches", "web_searches")):
            try:
                line[key] += float(details.get(source) or 0) if key == "seconds" else int(details.get(source) or 0)
            except (TypeError, ValueError):
                pass
    from core import cost_tracker
    result = {}
    for owner, kinds in out.items():
        lines = []
        for kind in KINDS:
            if kind not in kinds:
                continue
            l = kinds[kind]
            credits = to_credits(l["usd"], rate)
            lines.append({
                "kind": kind, "what": OWNER_WORDS[kind], "rows": l["rows"],
                "usd": round(l["usd"], 4), "ils": round(l["usd"] * cost_tracker.USD_TO_ILS, 2),
                "credits": None if credits is None else round(credits, 1),             # uallak credits; None = the unit is not set
                "usd_from_vendor_rate": round(l["usd_from_vendor_rate"], 4),
                "rows_with_no_money_figure": l["rows_with_no_money_figure"], "rows_paid_by_the_client": l["rows_paid_by_the_client"],
                **({"minutes": round(l["seconds"] / 60.0, 1)} if kind == "voice_talk" else {}),
                **({"characters": l["characters"]} if kind == "read_aloud" else {}),
                **({"tokens_in": l["tokens_in"], "tokens_out": l["tokens_out"], "web_searches": l["web_searches"]} if kind.startswith("model_") else {}),
            })
        lines.sort(key=lambda x: -x["usd"])
        usd = sum(l["usd"] for l in kinds.values())
        credits = to_credits(usd, rate)
        result[owner] = {"lines": lines, "usd": round(usd, 4), "ils": round(usd * cost_tracker.USD_TO_ILS, 2),
                         "credits": None if credits is None else round(credits, 1),
                         "rows_with_no_money_figure": sum(x["rows_with_no_money_figure"] for x in lines)}
    return result


def admin(month: str = "") -> dict:
    """The owner's page: this month (or `YYYY-MM`), per client and per kind, in money and in uallak credits. Reads only."""
    from core import cost_tracker
    start, end = _month_start(month)
    rate = rates()
    try:
        rows = _rows(start.isoformat(), end.isoformat())
    except Exception as e:
        print(f"[{SERVICE_NAME}] the cost rows were not read ({type(e).__name__})")
        return {"readable": False, "month": start.strftime("%Y-%m")}
    by_owner = summarize(rows, rate)
    names, packages = {}, {}
    for owner in by_owner:
        if owner.isdigit():
            try:
                from agents.client_agent import get_client
                from core import governance
                c = get_client(int(owner)) or {}
                names[owner] = c.get("business_name") or c.get("name") or ""
                packages[owner] = governance._package_credits(int(owner))
            except Exception:
                pass
    owners = [{"owner": o, "name": names.get(o, ""), "package_credits": packages.get(o), **v}
              for o, v in sorted(by_owner.items(), key=lambda kv: -kv[1]["usd"])]
    return {"readable": True, "month": start.strftime("%Y-%m"), "rows_read": len(rows), "owners": owners,
            "usd_to_ils": cost_tracker.USD_TO_ILS,
            "rates": {UNIT_SETTING: rate["unit"], **{key: rate[vendor] for vendor, key in VENDOR_RATE_SETTINGS.items()}},
            "notes": [
                "מקור אחד: טבלת client_costs. כל שורה הופכת קודם לדולר, ורק אז לקרדיט uallak לפי usd_per_uallak_credit.",
                "ריצות מודל: הטוקנים במחיר המודל. קול: הסכום שהספק החזיר, ואם לא החזיר - היחידות שלו כפול voice_usd_per_credit. מדיה בחשבון שלנו: היחידות כפול media_usd_per_credit.",
                "שורה שהספק לא החזיר לה סכום ואין לה שער: 'בלי נתון כסף'. היא לא נכנסת לסכום ולא לקרדיטים - לא אפס.",
                "עבודה במפתח של הלקוח עצמו היא עלות שלו מול הספק: נספרת בנפרד, לא הופכת לכסף ולא לקרדיטים שלנו.",
                "יחידות של ספק לא מוצגות בשום מקום ולא מחוברות זו לזו.",
            ]}
