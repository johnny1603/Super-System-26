"""WHAT WAS SPENT, AND ON WHAT - one record, two readers (the owner, 2026-12-07).

THE RECORD is the table `client_costs` (core/cost_tracker.record_cost): every model call, every voice conversation,
every read-aloud, every media generation writes ONE row there. Nothing here keeps a second copy.

  THE OWNER'S PAGE  `admin()` - per client and per kind of spending: how much of it (minutes, characters, runs),
                    in credits and in money.
  THE CLIENT'S PAGE `core/governance.credits()["by_kind"]` - credits only, never a currency, no vendor name.

Both sort a row with the SAME `kind_of` and count its credits with the SAME `credits_of`, so the two pages cannot
disagree about what a row was or how many credits it carried.

WHAT IS TRUE ABOUT THE UNITS, said here so nobody reads more into a number than it holds:
  - A row carries `credits` only when the vendor that did the work counts in credits (voice, media generation).
    A model run carries NO credits - it is measured in tokens and money. It is shown as money only; nothing converts
    it to credits, because no such rate was ever decided.
  - Voice credits become money ONLY through the admin setting `voice_usd_per_credit` (what one voice credit costs the
    owner, as he typed it) or the vendor's own money figure on the row. Neither = "not measured", never zero.
  - Media made on the CLIENT's own key is the client's cost with the vendor, not ours: listed, never added to our money.
"""
from datetime import datetime, timezone

SERVICE_NAME = "spend"

# kind -> what the owner reads. The client's words for the same kinds live on the client page (5 languages).
KINDS = ("voice_talk", "read_aloud", "media_image", "media_video", "media_other", "model_chat", "model_content",
         "model_seo", "model_research", "model_proposal", "model_other", "other")
OWNER_WORDS = {
    "voice_talk": "שיחה קולית עם סוכן", "read_aloud": "הקראת הודעה בקול", "media_image": "יצירת תמונות",
    "media_video": "יצירת וידאו", "media_other": "מדיה אחרת (מוזיקה, קול, דמות)", "model_chat": "ריצות מודל - צ'אט",
    "model_content": "ריצות מודל - תוכן, אתר וקמפיינים", "model_seo": "ריצות מודל - אורגני", "model_research": "ריצות מודל - מחקר",
    "model_proposal": "ריצות מודל - הצעות", "model_other": "ריצות מודל - אחר", "other": "אחר",
}


def credits_of(details) -> float:
    """The credits ONE cost row carries (0 when it carries none). The one definition both pages count with."""
    try:
        n = float((details or {}).get("credits") or 0)
    except (TypeError, ValueError):
        return 0.0
    return n if n > 0 else 0.0


def kind_of(category, details) -> str:
    """What a cost row WAS, from the row itself. The one definition both pages sort with."""
    category, details = str(category or ""), details if isinstance(details, dict) else {}
    if category == "voice_conversation":
        return "voice_talk"
    if category == "voice_read_aloud":
        return "read_aloud"
    is_model = any(k in details for k in ("input_tokens", "output_tokens"))
    if not is_model and (category == "client_paid_media_estimate" or details.get("kind") or "media" in category or "avatar" in category):
        made = str(details.get("kind") or "").lower()
        return "media_image" if "image" in made else "media_video" if "video" in made else "media_other"
    if is_model:
        from core import cost_tracker
        bucket = details.get("cost_category") or cost_tracker.meter_category(category, details.get("action", ""))
        return "model_" + bucket if "model_" + str(bucket) in KINDS else "model_other"
    return "other"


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


def summarize(rows: list, rate) -> dict:
    """Cost rows -> {owner: {"kinds": {kind: line}, totals}}. `rate` = USD per voice credit, or None."""
    from core import cost_tracker
    out = {}
    for row in rows:
        details = row.get("details") if isinstance(row.get("details"), dict) else {}
        if row.get("cost_category") and "cost_category" not in details:
            details = {**details, "cost_category": row["cost_category"]}
        kind, credits = kind_of(row.get("category"), details), credits_of(details)
        line = out.setdefault(_owner(row), {}).setdefault(kind, {
            "rows": 0, "credits": 0.0, "usd": 0.0, "usd_from_typed_rate": 0.0, "credits_with_no_money_figure": 0.0,
            "paid_by_the_client_credits": 0.0, "seconds": 0.0, "characters": 0, "tokens_in": 0, "tokens_out": 0, "web_searches": 0})
        line["rows"] += 1
        line["credits"] += credits
        if details.get("payer") == "client":
            line["paid_by_the_client_credits"] += credits          # the client's own key: not our money
        elif details.get("usd_known") is False:
            # a voice row whose vendor gave credits and no money: money exists only through the typed rate
            if credits and rate:
                line["usd_from_typed_rate"] += credits * rate
            else:
                line["credits_with_no_money_figure"] += credits
        else:
            line["usd"] += cost_tracker._row_usd(row)
        for key, source in (("seconds", "seconds"), ("characters", "chars"), ("tokens_in", "input_tokens"),
                            ("tokens_out", "output_tokens"), ("web_searches", "web_searches")):
            try:
                line[key] += float(details.get(source) or 0) if key == "seconds" else int(details.get(source) or 0)
            except (TypeError, ValueError):
                pass
    result = {}
    for owner, kinds in out.items():
        lines = []
        for kind in KINDS:
            if kind not in kinds:
                continue
            l = kinds[kind]
            usd = l["usd"] + l["usd_from_typed_rate"]
            carries_credits = not kind.startswith("model_") and kind != "other"
            lines.append({
                "kind": kind, "what": OWNER_WORDS[kind], "rows": l["rows"],
                "credits": round(l["credits"], 1) if (carries_credits or l["credits"]) else None,      # None = this kind has no credits
                "usd": round(usd, 4), "ils": round(usd * cost_tracker.USD_TO_ILS, 2),
                "usd_from_typed_rate": round(l["usd_from_typed_rate"], 4),
                "credits_with_no_money_figure": round(l["credits_with_no_money_figure"], 1),
                "paid_by_the_client_credits": round(l["paid_by_the_client_credits"], 1),
                **({"minutes": round(l["seconds"] / 60.0, 1)} if kind == "voice_talk" else {}),
                **({"characters": l["characters"]} if kind == "read_aloud" else {}),
                **({"tokens_in": l["tokens_in"], "tokens_out": l["tokens_out"], "web_searches": l["web_searches"]} if kind.startswith("model_") else {}),
            })
        lines.sort(key=lambda x: -x["usd"])
        usd = sum(x["usd"] for x in lines)
        result[owner] = {"lines": lines, "usd": round(usd, 4), "ils": round(usd * cost_tracker.USD_TO_ILS, 2),
                         "credits": round(sum(x["credits"] or 0 for x in lines), 1),
                         "credits_with_no_money_figure": round(sum(x["credits_with_no_money_figure"] for x in lines), 1)}
    return result


def admin(month: str = "") -> dict:
    """The owner's page: this month (or `YYYY-MM`), per client and per kind, in credits and in money. Reads only."""
    from core import cost_tracker, voice_meter
    start, end = _month_start(month)
    rate = voice_meter.usd_per_credit()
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
            "voice_usd_per_credit": rate,                 # None = not set: voice credits with no vendor money figure stay credits
            "notes": [
                "מקור אחד: טבלת client_costs. דף הלקוח קורא את אותן שורות, באותו מיון ובאותה ספירת קרדיטים.",
                "ריצות מודל נמדדות בכסף ובטוקנים בלבד - הן לא נושאות קרדיטים, ושום שער המרה לא הוחלט.",
                "קרדיטים של קול הופכים לכסף רק לפי הנתון של הספק או לפי ההגדרה voice_usd_per_credit. בלי שניהם: 'לא נמדד', לא אפס.",
                "מדיה שנוצרה במפתח של הלקוח עצמו היא עלות שלו מול הספק: מוצגת בקרדיטים, לא נכנסת לכסף שלנו.",
            ]}
