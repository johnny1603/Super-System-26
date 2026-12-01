"""Sales that happen outside the system (2026-12-01, docs/REPORTED-SALES.md).

In person, on WhatsApp, a returning customer: the owner (or Johnny for him)
tells the manager in one line and the sale counts — as BUSINESS, never as our
performance.

THREE ATTRIBUTION STATES, and `unknown` is an honest answer:

    attributed     tied to a channel by EVIDENCE the reporter gives: a coupon
                   code, a tracked link, a call that came from an ad
    self_reported  somebody SAID where it came from and we cannot verify it;
                   who said it is recorded (the customer, or the owner)
    unknown        no idea

NOTHING IS INFERRED. A channel with no evidence is `self_reported`; a sale
with no channel is `unknown`; there is no code path that fills a source in
from what was posted or advertised that week.

TWO NUMBERS, NEVER MERGED (`summary`):

    business revenue    every sale: the store's own, plus every reported one
    attributed revenue  only reported sales tied to a channel by evidence

`self_reported` money is shown BESIDE the attributed figure, as the
customer's own word, never added into it. The gap is shown.

A HAND-REPORTED SALE NEVER COUNTS TOWARD A TARGET (`COUNTS_TOWARD_TARGETS`).
The committed targets (governance §5) are read from measured counts in
core/quarter_goals and core/target_inputs; neither module reads this store,
and tests/test_reported_sales.py fails if one starts to. This protects the
client: walk-ins that flatter our numbers would have us scale a channel that
is not working, on his money.

ASKED ONCE. The source question is put by code, once, in the line that
confirms the sale (`asked`). "No" is an answer: the sale stays `unknown` and
is never asked about again.

REDUCING THE UNKNOWNS: when the unknown share of the reported sales of the
last 30 days passes `UNKNOWN_SHARE_TIP` (from `MIN_SALES_FOR_TIP` sales), the
owner is told once what fixes it (`tip`). The share is always on the
performance page.

Store: app_settings `reported_sales:{client_id}` (cleared with the client).
"""
import uuid
from datetime import date, datetime, timedelta, timezone

SERVICE_NAME = "reported_sales"
PREFIX = "reported_sales:"
LANGS = ("he", "en", "fr", "ar", "ru")
STATES = ("attributed", "self_reported", "unknown")
EVIDENCE = ("code", "tracked_link", "ad_call")
SAID_BY = ("customer", "owner")
CHANNELS = ("instagram", "facebook", "google", "tiktok", "youtube", "website", "whatsapp", "referral", "returning", "walk_in", "other")
COUNTS_TOWARD_TARGETS = False       # hard rule (governance §5): no hand-reported sale, whatever its source
UNKNOWN_SHARE_TIP = 0.4
MIN_SALES_FOR_TIP = 5
WINDOW_DAYS = 30
KEEP = 3000
MAX_AGE_DAYS = 366


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> date:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Jerusalem")).date()


# ─── Doors (patched in tests) ────────────────────────────────────────────────

def _db():
    from agents.client_agent import _db as db
    return db()


def _read(client_id: int) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": value,
                                        "updated_at": _now().isoformat()}, on_conflict="key").execute()


def _store_revenue(client_id: int, days: int):
    """The store's own net revenue for the window, or None when there is no
    store or it cannot be read (never a guessed zero)."""
    from core import performance
    for window in (performance._store_sales(client_id) or {}).get("windows") or []:
        if window.get("days") == days and window.get("revenue") is not None:
            return float(window["revenue"])
    return None


# ─── One report ──────────────────────────────────────────────────────────────

def clean(fields: dict, today: date = None) -> dict:
    """A report as it may be stored; ValueError names what is wrong. The
    attribution state is DECIDED HERE from what was given, never taken on
    trust: evidence -> attributed; a channel somebody named -> self_reported;
    nothing -> unknown."""
    fields = fields if isinstance(fields, dict) else {}
    today = today or _today()
    amount = float(fields.get("amount_ils") or 0)
    if not 1 <= amount <= 10_000_000:
        raise ValueError("the amount is missing or out of range")
    count = int(float(1 if fields.get("count") in (None, "") else fields["count"]))
    if not 1 <= count <= 500:
        raise ValueError("the number of sales is out of range")
    try:
        day = date.fromisoformat(str(fields.get("date") or today.isoformat())[:10])
    except ValueError:
        raise ValueError("the date is not a date")
    if day > today or day < today - timedelta(days=MAX_AGE_DAYS):
        raise ValueError("the date is in the future or more than a year back")
    out = {"amount_ils": round(amount, 2), "count": count, "date": day.isoformat(), "attribution": "unknown"}
    channel = str(fields.get("channel") or "").strip().lower()
    if channel:
        if channel not in CHANNELS:
            raise ValueError("unknown channel")
        evidence_kind = str(fields.get("evidence_kind") or "").strip().lower()
        evidence = " ".join(str(fields.get("evidence") or "").split())[:80]
        if evidence_kind in EVIDENCE and evidence:
            out.update(attribution="attributed", channel=channel, evidence_kind=evidence_kind, evidence=evidence)
        else:
            said = str(fields.get("said_by") or "owner").strip().lower()
            out.update(attribution="self_reported", channel=channel, said_by=said if said in SAID_BY else "owner")
        label = " ".join(str(fields.get("channel_label") or "").split())[:40]
        if channel == "other" and label:
            out["channel_label"] = label
        covered = int(float(fields.get("source_count") or count))
        if not 1 <= covered <= count:
            raise ValueError("the source covers more sales than were reported")
        if covered < count:
            # the source is known for SOME of them: their money is only known when it was said separately
            out["source_count"] = covered
            part = fields.get("source_amount_ils")
            if part not in (None, ""):
                part = float(part)
                if not 0 < part <= amount:
                    raise ValueError("the sourced amount is larger than the total")
                out["source_amount_ils"] = round(part, 2)
    return out


def sales(client_id: int) -> list:
    return list(_read(client_id).get("sales") or [])


def record(client_id: int, fields: dict, by: str = "client", today: date = None) -> dict:
    """Store one report. Returns {"sale", "ask_source"}: `ask_source` is True
    exactly once per sale whose source is not known — the caller asks, and the
    sale is marked as asked so nobody asks again."""
    entry = clean(fields, today)
    ask = entry["attribution"] == "unknown" or "source_count" in entry
    entry.update(id=uuid.uuid4().hex[:10], reported_by=str(by)[:40], reported_at=_now().isoformat(), asked=ask)
    value = _read(client_id)
    value["sales"] = (list(value.get("sales") or []) + [entry])[-KEEP:]
    _write(client_id, value)
    return {"sale": entry, "ask_source": ask}


def last_open(client_id: int):
    """The newest sale whose source is still unknown and which was asked about
    — the one an answer to the question belongs to. None when there is none."""
    for entry in reversed(sales(client_id)):
        if entry.get("asked") and (entry.get("attribution") == "unknown" or "source_count" in entry) and not entry.get("answered"):
            return entry
    return None


def set_source(client_id: int, sale_id: str, fields: dict) -> dict:
    """The answer to the one question: a channel (with evidence -> attributed,
    without -> self_reported). The amount, count and date never change here."""
    value = _read(client_id)
    rows = list(value.get("sales") or [])
    for entry in rows:
        if entry.get("id") == str(sale_id):
            new = clean({**fields, "amount_ils": entry["amount_ils"], "count": entry["count"], "date": entry["date"]},
                        today=date.fromisoformat(entry["date"]))
            if new["attribution"] == "unknown":
                raise ValueError("no source was given")
            for key in ("attribution", "channel", "channel_label", "said_by", "evidence_kind", "evidence", "source_count", "source_amount_ils"):
                entry.pop(key, None)
            entry.update({k: v for k, v in new.items() if k not in ("amount_ils", "count", "date")})
            entry["answered"] = True
            value["sales"] = rows
            _write(client_id, value)
            return entry
    raise ValueError("no such sale")


# ─── The two numbers ─────────────────────────────────────────────────────────

def _split(entry: dict) -> dict:
    """One report as money and count per state. A source that covers only some
    of the sales moves their COUNT; their money moves only when it was said
    separately — it is never divided by a guess."""
    out = {s: {"count": 0, "amount": 0.0} for s in STATES}
    state, count, amount = entry.get("attribution") or "unknown", int(entry.get("count") or 1), float(entry.get("amount_ils") or 0)
    if state == "unknown" or "source_count" not in entry:
        out[state if state in STATES else "unknown"] = {"count": count, "amount": amount}
        return out
    covered, part = int(entry["source_count"]), entry.get("source_amount_ils")
    out[state] = {"count": covered, "amount": float(part) if part is not None else 0.0}
    out["unknown"] = {"count": count - covered, "amount": amount - (float(part) if part is not None else 0.0)}
    return out


def summary(client_id: int, days: int = WINDOW_DAYS, today: date = None) -> dict:
    """The window's two numbers and the gap. Never raises on an unreadable
    store: `store_revenue` is then None and the business figure says it holds
    the reported sales only."""
    today = today or _today()
    since = (today - timedelta(days=days - 1)).isoformat()
    totals = {s: {"count": 0, "amount": 0.0} for s in STATES}
    channels = {}
    for entry in sales(client_id):
        if not since <= str(entry.get("date") or "") <= today.isoformat():
            continue
        for state, part in _split(entry).items():
            totals[state]["count"] += part["count"]
            totals[state]["amount"] += part["amount"]
        if entry.get("channel") and entry.get("attribution") in ("attributed", "self_reported"):
            key = (entry["attribution"], entry["channel"])
            channels[key] = channels.get(key, 0) + int(entry.get("source_count") or entry.get("count") or 1)
    try:
        store = _store_revenue(client_id, days)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: store revenue unreadable ({type(e).__name__})")
        store = None
    reported = sum(t["amount"] for t in totals.values())
    count = sum(t["count"] for t in totals.values())
    business = reported + (store or 0.0)
    attributed = totals["attributed"]["amount"]
    return {"days": days, "reported_count": count, "reported_revenue": round(reported, 2),
            "store_revenue": None if store is None else round(store, 2), "business_revenue": round(business, 2),
            "attributed_revenue": round(attributed, 2), "gap": round(business - attributed, 2),
            "self_reported": {"count": totals["self_reported"]["count"], "revenue": round(totals["self_reported"]["amount"], 2)},
            "unknown": {"count": totals["unknown"]["count"], "revenue": round(totals["unknown"]["amount"], 2),
                        "share": round(totals["unknown"]["count"] / count, 2) if count else None},
            "attributed": {"count": totals["attributed"]["count"]},
            "channels": [{"attribution": a, "channel": c, "count": n} for (a, c), n in sorted(channels.items())],
            "counts_toward_targets": COUNTS_TOWARD_TARGETS}


def tip_due(client_id: int, today: date = None) -> bool:
    """True ONCE: when the unknown share first passes the threshold. Marks it
    said, so the owner is told what fixes it one time and not nagged."""
    now = summary(client_id, today=today)
    share = now["unknown"]["share"]
    if now["reported_count"] < MIN_SALES_FOR_TIP or share is None or share < UNKNOWN_SHARE_TIP:
        return False
    value = _read(client_id)
    if value.get("tip_said_at"):
        return False
    value["tip_said_at"] = _now().isoformat()
    _write(client_id, value)
    return True


# ─── Words ───────────────────────────────────────────────────────────────────

CHANNEL_NAMES = {
    "instagram": _five("אינסטגרם", "Instagram", "Instagram", "إنستغرام", "Instagram"),
    "facebook": _five("פייסבוק", "Facebook", "Facebook", "فيسبوك", "Facebook"),
    "google": _five("גוגל", "Google", "Google", "جوجل", "Google"),
    "tiktok": _five("טיקטוק", "TikTok", "TikTok", "تيك توك", "TikTok"),
    "youtube": _five("יוטיוב", "YouTube", "YouTube", "يوتيوب", "YouTube"),
    "website": _five("האתר", "the website", "le site", "الموقع", "сайт"),
    "whatsapp": _five("וואטסאפ", "WhatsApp", "WhatsApp", "واتساب", "WhatsApp"),
    "referral": _five("המלצה של מישהו", "a recommendation", "une recommandation", "توصية", "рекомендация"),
    "returning": _five("לקוח חוזר", "a returning customer", "un client fidèle", "عميل عائد", "постоянный клиент"),
    "walk_in": _five("עבר ליד העסק", "walked in", "passage devant le commerce", "مرّ بالمحل", "зашёл с улицы"),
    "other": _five("אחר", "other", "autre", "آخر", "другое"),
}
T = {
    "title": _five("מכירות שדיווחתם (מחוץ לאתר)", "Sales you reported (outside the site)", "Ventes que vous avez déclarées (hors site)",
                   "مبيعات أبلغتم عنها (خارج الموقع)", "Продажи, о которых вы сообщили (вне сайта)"),
    "period": _five("{days} הימים האחרונים", "the last {days} days", "les {days} derniers jours", "آخر {days} يومًا", "последние {days} дней"),
    "business": _five("הכנסות העסק: {amount}", "Business revenue: {amount}", "Chiffre d'affaires de l'entreprise : {amount}",
                      "إيرادات النشاط: {amount}", "Выручка бизнеса: {amount}"),
    "business_parts": _five("מהאתר {store}, ממה שדיווחתם {reported} ({sales})", "{store} from the site, {reported} from what you reported ({sales})",
                            "{store} du site, {reported} de ce que vous avez déclaré ({sales})", "{store} من الموقع، و{reported} مما أبلغتم عنه ({sales})",
                            "{store} с сайта, {reported} из ваших сообщений ({sales})"),
    "business_reported": _five("כולן ממה שדיווחתם, {sales}", "all of it from what you reported, {sales}",
                               "entièrement ce que vous avez déclaré, {sales}",
                               "كلها مما أبلغتم عنه، {sales}", "всё из ваших сообщений, {sales}"),
    "attributed": _five("מתוכן נקשרו לערוץ בהוכחה (קוד, קישור או שיחה ממודעה): {amount}",
                        "Of these, tied to a channel by evidence (a code, a link or a call from an ad): {amount}",
                        "Dont rattachées à un canal par une preuve (code, lien ou appel issu d'une annonce) : {amount}",
                        "منها مرتبط بقناة بدليل (رمز أو رابط أو اتصال من إعلان): {amount}",
                        "Из них привязано к каналу по подтверждению (код, ссылка или звонок с рекламы): {amount}"),
    "gap": _five("ההפרש, שאיננו יודעים לקשור לערוץ: {amount}", "The gap, which we cannot tie to a channel: {amount}",
                 "L'écart, que nous ne savons pas rattacher à un canal : {amount}", "الفارق الذي لا نستطيع ربطه بقناة: {amount}",
                 "Разница, которую мы не можем привязать к каналу: {amount}"),
    "said": _five("לפי מה שנאמר לכם, בלי שנוכל לאמת (לא נכלל במספר שנקשר לערוץ): {sales}{amount}",
                  "By what you were told, which we cannot verify (not included in the figure tied to a channel): {sales}{amount}",
                  "D'après ce qu'on vous a dit, sans vérification possible (non inclus dans le chiffre rattaché à un canal) : {sales}{amount}",
                  "بحسب ما قيل لكم، دون إمكانية التحقق (غير مشمول في الرقم المرتبط بقناة): {sales}{amount}",
                  "Со слов, без возможности проверить (не входит в цифру, привязанную к каналу): {sales}{amount}"),
    "unknown": _five("{pct}% מהמכירות שדיווחתם: אנחנו לא יודעים מאיפה הגיעו ({sales})", "{pct}% of the sales you reported: we do not know where they came from ({sales})",
                     "{pct} % des ventes déclarées : nous ne savons pas d'où elles viennent ({sales})",
                     "{pct}% من المبيعات التي أبلغتم عنها: لا نعرف من أين جاءت ({sales})",
                     "{pct}% продаж, о которых вы сообщили: мы не знаем, откуда они пришли ({sales})"),
    "not_targets": _five("מכירות שדיווחתם אינן נספרות ליעדים שסיכמנו. היעדים נמדדים רק על מה שנמדד.",
                         "Sales you report do not count toward the targets we agreed. The targets are measured only on what is measured.",
                         "Les ventes que vous déclarez ne comptent pas pour les objectifs convenus. Ceux-ci ne sont mesurés que sur ce qui est mesuré.",
                         "المبيعات التي تبلغون عنها لا تُحتسب ضمن الأهداف المتفق عليها. الأهداف تُقاس فقط على ما قيس.",
                         "Продажи, о которых вы сообщаете, не идут в счёт согласованных целей. Цели измеряются только по измеренному."),
    "none": _five("עוד לא דיווחתם על מכירות מחוץ לאתר. כתבו למנהל בצ'אט, למשל: ״נמכר זוג ב-650״.",
                  "You have not reported sales outside the site yet. Write to the manager in the chat, for example: \"sold a pair for 650\".",
                  "Vous n'avez pas encore déclaré de ventes hors site. Écrivez au responsable dans le chat, par exemple : « une paire vendue 650 ».",
                  "لم تبلغوا بعد عن مبيعات خارج الموقع. اكتبوا للمدير في المحادثة، مثلًا: \"بيع زوج بـ650\".",
                  "Вы ещё не сообщали о продажах вне сайта. Напишите менеджеру в чат, например: «продана пара за 650»."),
    "recorded": _five("נרשם ✓", "Recorded ✓", "Enregistré ✓", "تم التسجيل ✓", "Записано ✓"),
    "sale_one": _five("מכירה אחת, {amount}, {date}", "one sale, {amount}, {date}", "une vente, {amount}, {date}",
                      "عملية بيع واحدة، {amount}، {date}", "одна продажа, {amount}, {date}"),
    "sale_many": _five("{n} מכירות, {amount} ביחד, {date}", "{n} sales, {amount} together, {date}", "{n} ventes, {amount} au total, {date}",
                       "{n} مبيعات، {amount} معًا، {date}", "{n} продаж, {amount} вместе, {date}"),
    "ask": _five("ידוע איך הגיע אליכם? אם לא, זה בסדר גמור: יירשם ״לא ידוע״ ולא אשאל שוב.",
                 "Do you know how they found you? If not, that is completely fine: it stays \"unknown\" and I will not ask again.",
                 "Savez-vous comment ils vous ont trouvés ? Sinon, aucun souci : cela reste « inconnu » et je ne redemanderai pas.",
                 "هل تعرفون كيف وصل إليكم؟ إن لم تعرفوا فلا بأس إطلاقًا: يبقى \"غير معروف\" ولن أسأل مرة أخرى.",
                 "Известно, как он вас нашёл? Если нет — ничего страшного: останется «неизвестно», и я больше не спрошу."),
    "ask_rest": _five("ועל השאר, ידוע איך הגיעו? אם לא, זה בסדר גמור: יירשם ״לא ידוע״ ולא אשאל שוב.",
                      "And the rest, do you know how they found you? If not, that is completely fine: it stays \"unknown\" and I will not ask again.",
                      "Et pour les autres, savez-vous comment ils vous ont trouvés ? Sinon, aucun souci : cela reste « inconnu » et je ne redemanderai pas.",
                      "وعن البقية، هل تعرفون كيف وصلوا؟ إن لم تعرفوا فلا بأس: يبقى \"غير معروف\" ولن أسأل مرة أخرى.",
                      "А остальные — известно, как они вас нашли? Если нет — ничего страшного: останется «неизвестно», и я больше не спрошу."),
    "source_said": _five("המקור: {channel}, לפי מה ש{who}. אי אפשר לאמת, אז זה מוצג בנפרד ולא נספר לערוץ.",
                         "Source: {channel}, by what {who}. It cannot be verified, so it is shown separately and not counted to the channel.",
                         "Source : {channel}, d'après ce que {who}. Invérifiable, donc affiché à part et non compté pour le canal.",
                         "المصدر: {channel}، بحسب ما {who}. لا يمكن التحقق، لذا يُعرض منفصلًا ولا يُحتسب للقناة.",
                         "Источник: {channel}, со слов — {who}. Проверить нельзя, поэтому показывается отдельно и каналу не засчитывается."),
    "who_customer": _five("הלקוח אמר", "the customer said", "le client a dit", "قاله العميل", "сказал клиент"),
    "who_owner": _five("אמרתם", "you said", "vous avez dit", "قلتموه", "сказали вы"),
    "source_proved": _five("המקור: {channel}, לפי {evidence}.", "Source: {channel}, by {evidence}.", "Source : {channel}, d'après {evidence}.",
                           "المصدر: {channel}، بحسب {evidence}.", "Источник: {channel}, по {evidence}."),
    "source_unknown": _five("מקור: לא ידוע", "Source: unknown", "Source : inconnue", "المصدر: غير معروف", "Источник: неизвестен"),
    "tip": _five(
        "ועוד דבר, פעם אחת: {pct}% מהמכירות שדיווחתם בחודש האחרון הגיעו ממקור שאיננו יודעים. שלושה דברים מקטינים את זה: לשאול בקופה ״איך שמעת עלינו?״, קוד קופון נפרד לכל ערוץ, או דף נחיתה ייעודי לקמפיין. כך תדעו אילו ערוצים באמת מביאים לקוחות.",
        "One more thing, once: {pct}% of the sales you reported in the last month came from a source we do not know. Three things reduce that: asking \"how did you hear about us?\" at checkout, a separate coupon code for each channel, or a dedicated landing page for a campaign. That is how you learn which channels really bring customers.",
        "Encore une chose, une seule fois : {pct} % des ventes déclarées ce dernier mois viennent d'une source que nous ne connaissons pas. Trois choses réduisent cela : demander « comment nous avez-vous connus ? » à la caisse, un code promo distinct par canal, ou une page d'atterrissage dédiée à une campagne. C'est ainsi que vous saurez quels canaux amènent vraiment des clients.",
        "وأمر آخر، لمرة واحدة: {pct}% من المبيعات التي أبلغتم عنها في الشهر الأخير جاءت من مصدر لا نعرفه. ثلاثة أمور تقلّل ذلك: سؤال \"كيف سمعت عنا؟\" عند الدفع، رمز قسيمة منفصل لكل قناة، أو صفحة هبوط مخصصة للحملة. هكذا تعرفون أي القنوات تجلب العملاء فعلًا.",
        "И ещё одно, один раз: {pct}% продаж, о которых вы сообщили за последний месяц, пришли из неизвестного нам источника. Это уменьшают три вещи: вопрос «как вы о нас узнали?» при оплате, отдельный промокод для каждого канала или отдельная посадочная страница для кампании. Так вы узнаете, какие каналы действительно приводят клиентов."),
    "evidence": {"code": _five("קוד ״{value}״", "the code \"{value}\"", "le code « {value} »", "الرمز \"{value}\"", "коду «{value}»"),
                 "tracked_link": _five("קישור מעקב ({value})", "a tracked link ({value})", "un lien suivi ({value})", "رابط تتبّع ({value})", "отслеживаемой ссылке ({value})"),
                 "ad_call": _five("שיחה שהגיעה ממודעה ({value})", "a call that came from an ad ({value})", "un appel issu d'une annonce ({value})",
                                  "اتصال جاء من إعلان ({value})", "звонку с рекламы ({value})")},
}


def _pick(table: dict, lang: str) -> str:
    return table.get(lang) or table["en"]


def _money(value, lang: str) -> str:
    from core import client_language
    return client_language.fmt_money(round(float(value)), lang)


def channel_name(entry: dict, lang: str) -> str:
    if entry.get("channel") == "other" and entry.get("channel_label"):
        return entry["channel_label"]
    return _pick(CHANNEL_NAMES.get(entry.get("channel"), CHANNEL_NAMES["other"]), lang)


def source_line(entry: dict, lang: str) -> str:
    """What is on record about where one sale came from — and how we know."""
    lang = lang if lang in LANGS else "he"
    state = entry.get("attribution")
    if state == "attributed":
        evidence = _pick(T["evidence"][entry["evidence_kind"]], lang).replace("{value}", entry.get("evidence") or "")
        return _pick(T["source_proved"], lang).replace("{channel}", channel_name(entry, lang)).replace("{evidence}", evidence)
    if state == "self_reported":
        who = _pick(T["who_customer" if entry.get("said_by") == "customer" else "who_owner"], lang)
        return _pick(T["source_said"], lang).replace("{channel}", channel_name(entry, lang)).replace("{who}", who)
    return _pick(T["source_unknown"], lang)


def sale_line(entry: dict, lang: str) -> str:
    """How many, how much, when — as the card and the confirmation both say it."""
    from core import client_language
    lang = lang if lang in LANGS else "he"
    key = "sale_one" if int(entry.get("count") or 1) == 1 else "sale_many"
    return (_pick(T[key], lang).replace("{n}", str(entry.get("count"))).replace("{amount}", _money(entry["amount_ils"], lang))
            .replace("{date}", client_language.fmt_date(entry["date"], lang)))


def recorded_line(entry: dict, lang: str) -> str:
    lang = lang if lang in LANGS else "he"
    return f"{_pick(T['recorded'], lang)} {sale_line(entry, lang)}."


def confirmation(client_id: int, result: dict, lang: str) -> str:
    """What the reporter reads after the sale is stored: what was recorded,
    the source as known, the ONE question when it is not, and — once — what
    reduces the unknowns."""
    lang = lang if lang in LANGS else "he"
    entry = result["sale"]
    lines = [recorded_line(entry, lang)]
    if entry["attribution"] != "unknown":
        lines.append(source_line(entry, lang))
    if result.get("ask_source"):
        lines.append(_pick(T["ask_rest" if entry["attribution"] != "unknown" else "ask"], lang))
    try:
        if tip_due(client_id):
            share = summary(client_id)["unknown"]["share"] or 0
            lines.append(_pick(T["tip"], lang).replace("{pct}", str(int(round(share * 100)))))
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: tip not checked ({type(e).__name__})")
    return "\n".join(lines)


def view(client_id: int, lang: str = "he", today: date = None) -> dict:
    """The block on the performance page: two numbers on separate lines, the
    gap, the customers' own word beside them, and the unknown share."""
    lang = lang if lang in LANGS else "he"
    now = summary(client_id, today=today)
    out = {"title": _pick(T["title"], lang), "period": _pick(T["period"], lang).replace("{days}", str(now["days"])),
           "summary": now, "lines": [], "unknown_line": "", "note": _pick(T["not_targets"], lang)}
    if not now["reported_count"]:
        out["empty"] = _pick(T["none"], lang)
        return out
    from core import client_language
    sales = lambda count: client_language.counted(count, "sales", lang)                    # noqa: E731  "מכירה אחת", never "1 מכירות"
    parts = (_pick(T["business_parts"], lang).replace("{store}", _money(now["store_revenue"], lang))
             if now["store_revenue"] is not None else _pick(T["business_reported"], lang))
    parts = parts.replace("{reported}", _money(now["reported_revenue"], lang)).replace("{sales}", sales(now["reported_count"]))
    out["lines"] = [_pick(T["business"], lang).replace("{amount}", _money(now["business_revenue"], lang)) + f" ({parts})",
                    _pick(T["attributed"], lang).replace("{amount}", _money(now["attributed_revenue"], lang)),
                    _pick(T["gap"], lang).replace("{amount}", _money(now["gap"], lang))]
    said = now["self_reported"]
    if said["count"]:
        amount = f", {_money(said['revenue'], lang)}" if said["revenue"] else ""
        out["lines"].append(_pick(T["said"], lang).replace("{sales}", sales(said["count"])).replace("{amount}", amount))
    if now["unknown"]["count"]:
        out["unknown_line"] = (_pick(T["unknown"], lang).replace("{pct}", str(int(round((now["unknown"]["share"] or 0) * 100))))
                               .replace("{sales}", sales(now["unknown"]["count"])))
    return out
