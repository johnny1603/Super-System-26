"""A campaign that did not prove itself: LEARNING or NEGLIGENCE (2026-12-01,
knowledge/client-governance.md §4, docs/CAMPAIGN-VERDICT.md).

We commit to a three-month ACCOUNT target, not to a campaign (§5). Campaigns
are tests, and a test that is stopped early is normal work — it is reported as
what it taught and where the budget moves, with no apology. What IS apologised
for is budget that burned because nobody acted in time: the client paid for
attention they did not get.

THE LINE IS HERE, IN CODE, not in a prompt:

    underperforming   running, the account IS measuring, and in the last
                      UNDERPERFORMING_WINDOW_DAYS it spent at least
                      UNDERPERFORMING_MIN_SPEND_ILS with no counted result
    the window        from the first day of the week that showed it, until the
                      day the campaign was stopped
    LEARNING          the window is at most LEARNING_MAX_DAYS long AND what was
                      spent in it is at most LEARNING_MAX_SPEND_SHARE of the
                      client's monthly advertising budget
    NEGLIGENCE        anything past either limit

An account that is NOT measuring is never judged here: money going out with
nothing counted is a measurement problem (core/conversion_measurement), and a
campaign cannot be said to have failed when nobody was counting.

The owner is alerted at WARN_AT_DAYS, while it is still learning, and again on
the day a still-running campaign crosses the line.

What is spent in the window is ACCUMULATED from the daily scans' 7-day
figures, so it is approximate and the text says "about". When the monthly
budget is not on record the spend limit cannot be applied and the verdict
rests on the days alone (`judge` says which limits were applied).

Store: app_settings `campaign_watch:{client_id}` (cleared with the client).
"""
from datetime import date, datetime, timedelta, timezone

SERVICE_NAME = "campaign_verdict"
PREFIX = "campaign_watch:"
LANGS = ("he", "en", "fr", "ar", "ru")
KINDS = ("learning", "negligence")
UNDERPERFORMING_WINDOW_DAYS = 7
UNDERPERFORMING_MIN_SPEND_ILS = 150      # = the ads agents' PERF_ZERO_CONV_MIN_COST_ILS
LEARNING_MAX_DAYS = 14
LEARNING_MAX_SPEND_SHARE = 0.5           # of the client's monthly advertising budget
WARN_AT_DAYS = 10
RUNNING = ("ENABLED", "ACTIVE")
FEW_CLICKS = 20                          # under this in the window, the ad itself was not clicked
KEEP_CLOSED = 30
REPORT_DAYS = 8                          # a closed campaign is in the weekly summary for this long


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


def _monthly_budget(client_id: int):
    from core import target_inputs
    try:
        return float(target_inputs.recorded(client_id).get("budget_ils") or 0) or None
    except Exception:
        return None


def _alert(lines: list):
    from core.agent_base import agent_alert
    agent_alert(SERVICE_NAME, lines)


# ─── The line ────────────────────────────────────────────────────────────────

def underperforming(campaign: dict, measuring: str) -> bool:
    last = campaign.get("last7") or {}
    return (measuring == "measuring" and campaign.get("status") in RUNNING
            and float(last.get("cost") or 0) >= UNDERPERFORMING_MIN_SPEND_ILS and float(last.get("conversions") or 0) == 0)


def judge(days: int, spent: float, monthly_budget=None) -> dict:
    """LEARNING or NEGLIGENCE for one window. `over` names each limit that was
    passed; `spend_limit` is None when the budget is not on record."""
    limit = round(float(monthly_budget) * LEARNING_MAX_SPEND_SHARE, 2) if monthly_budget else None
    over = (["days"] if int(days) > LEARNING_MAX_DAYS else []) + (["spend"] if limit is not None and float(spent) > limit else [])
    return {"kind": "negligence" if over else "learning", "days": int(days), "spent": round(float(spent), 2),
            "days_limit": LEARNING_MAX_DAYS, "spend_limit": limit, "over": over}


# ─── The daily observation (called by the ads agents' health scans) ──────────

def observe(client_id: int, platform: str, campaigns: list, measuring: str, today: date = None) -> dict:
    """One day's look at a platform's campaigns. Opens a watch on a campaign
    that starts underperforming, adds to what it spent while it keeps running,
    drops a campaign that recovered, and CLOSES one that was stopped — with
    its verdict. Returns {"opened", "closed", "warned"} (keys). Never judges an
    account that is not measuring."""
    today = today or _today()
    value = _read(client_id)
    watching, closed = dict(value.get("watching") or {}), list(value.get("closed") or [])
    budget = _monthly_budget(client_id)
    out, changed, alerts = {"opened": [], "closed": [], "warned": []}, False, []
    for c in campaigns or []:
        key = f"{platform}:{c.get('id')}"
        last = c.get("last7") or {}
        entry = watching.get(key)
        if not entry:
            if underperforming(c, measuring):
                watching[key] = {"platform": platform, "id": str(c.get("id")), "name": str(c.get("name") or "")[:80],
                                 "since": (today - timedelta(days=UNDERPERFORMING_WINDOW_DAYS)).isoformat(),
                                 "spent": round(float(last.get("cost") or 0), 2), "clicks": int(last.get("clicks") or 0),
                                 "last_seen": today.isoformat(), "warned": []}
                out["opened"].append(key)
                changed = True
            continue
        gap = max(0, min(UNDERPERFORMING_WINDOW_DAYS, (today - date.fromisoformat(entry["last_seen"])).days))
        days = (today - date.fromisoformat(entry["since"])).days
        if c.get("status") not in RUNNING:                       # somebody acted: the window is over
            verdict = judge(days, entry["spent"], budget)
            closed.append({**{k: entry[k] for k in ("platform", "id", "name", "since", "clicks")}, **verdict,
                           "acted_at": today.isoformat(), "key": key})
            watching.pop(key)
            out["closed"].append(key)
            changed = True
            continue
        if measuring == "measuring" and float(last.get("conversions") or 0) > 0:
            watching.pop(key)                                    # it started bringing results: nothing to report
            changed = True
            continue
        if gap:
            share = gap / UNDERPERFORMING_WINDOW_DAYS
            entry["spent"] = round(entry["spent"] + float(last.get("cost") or 0) * share, 2)
            entry["clicks"] = int(entry["clicks"] + int(last.get("clicks") or 0) * share)
            entry["last_seen"] = today.isoformat()
            changed = True
        now = judge(days, entry["spent"], budget)
        for mark, due in (("warn", days >= WARN_AT_DAYS and now["kind"] == "learning"), ("over", now["kind"] == "negligence")):
            if due and mark not in entry["warned"]:
                entry["warned"].append(mark)
                out["warned"].append(key)
                changed = True
                left = LEARNING_MAX_DAYS - days
                alerts.append(
                    f"client {client_id}: campaign '{entry['name']}' ({platform} {entry['id']}) has run {days} days with no result, "
                    f"about {entry['spent']} ILS spent. "
                    + (f"Stop or redirect it within {left} day(s): after day {LEARNING_MAX_DAYS} it is reported to the client as "
                       f"our negligence, not as learning." if mark == "warn" else
                       f"PAST THE LINE ({', '.join(now['over'])}): when it is stopped it will be reported to the client as "
                       f"budget we should have stopped earlier, with an apology."))
    if changed:
        value["watching"], value["closed"] = watching, closed[-KEEP_CLOSED:]
        _write(client_id, value)
    if alerts:
        try:
            _alert(alerts)
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: alert not sent ({type(e).__name__})")
    return out


def note(client_id: int, key: str, moving_to: str) -> bool:
    """Where the stopped campaign's budget moves, in the owner's words — the
    one thing the code cannot know. Shown in the report as said."""
    value = _read(client_id)
    for entry in value.get("closed") or []:
        if entry.get("key") == key:
            entry["moving_to"] = " ".join(str(moving_to or "").split())[:160]
            _write(client_id, value)
            return True
    return False


def recent(client_id: int, today: date = None) -> dict:
    """{"closed": [...], "watching": [...]} for the weekly summary and the
    agents' data: campaigns stopped in the last REPORT_DAYS, and those still
    running without a result."""
    today = today or _today()
    value = _read(client_id)
    since = (today - timedelta(days=REPORT_DAYS)).isoformat()
    watching = [{**e, "days": (today - date.fromisoformat(e["since"])).days} for e in (value.get("watching") or {}).values()]
    return {"closed": [e for e in value.get("closed") or [] if str(e.get("acted_at") or "") >= since], "watching": watching}


# ─── Words: a professional redirecting, or an apology that is owed ───────────

T = {
    "learning": _five("הקמפיין ״{name}״ לא הוכיח את עצמו, ועצרנו אותו. הוא רץ {days} ימים ועלה כ-{spent}.",
                      "The campaign \"{name}\" did not prove itself, and we stopped it. It ran {days} days and cost about {spent}.",
                      "La campagne « {name} » n'a pas fait ses preuves, et nous l'avons arrêtée. Elle a tourné {days} jours et coûté environ {spent}.",
                      "حملة \"{name}\" لم تثبت نفسها، وأوقفناها. استمرت {days} يومًا وكلّفت نحو {spent}.",
                      "Кампания «{name}» себя не оправдала, и мы её остановили. Она шла {days} дней и стоила около {spent}."),
    "learned_clicked": _five("מה שלמדנו ממנו: אנשים לחצו על המודעה ({clicks} קליקים) ולא המשיכו לפנייה. העניין קיים, והחסם נמצא אחרי הקליק: בדף או בהצעה.",
                             "What we learned from it: people clicked the ad ({clicks} clicks) and did not go on to enquire. The interest is there, and the block comes after the click: the page or the offer.",
                             "Ce que nous en avons appris : les gens ont cliqué sur l'annonce ({clicks} clics) sans aller jusqu'à la demande. L'intérêt existe, et le blocage vient après le clic : la page ou l'offre.",
                             "ما تعلّمناه منها: نقر الناس على الإعلان ({clicks} نقرة) ولم يكملوا إلى الاستفسار. الاهتمام موجود، والعائق بعد النقرة: الصفحة أو العرض.",
                             "Что мы из неё узнали: люди кликали по объявлению ({clicks} кликов), но не оставляли заявку. Интерес есть, а препятствие — после клика: страница или предложение."),
    "learned_ignored": _five("מה שלמדנו ממנו: המודעה כמעט לא קיבלה קליקים ({clicks}). המסר או הקהל שבחרנו לא פגעו, ואת זה מחליפים.",
                             "What we learned from it: the ad was hardly clicked ({clicks}). The message or the audience we chose missed, and that is what gets replaced.",
                             "Ce que nous en avons appris : l'annonce n'a presque pas été cliquée ({clicks}). Le message ou l'audience choisis n'ont pas porté, et c'est ce que l'on remplace.",
                             "ما تعلّمناه منها: الإعلان لم يحصل تقريبًا على نقرات ({clicks}). الرسالة أو الجمهور الذي اخترناه لم يصب، وهذا ما نستبدله.",
                             "Что мы из неё узнали: по объявлению почти не кликали ({clicks}). Сообщение или выбранная аудитория не попали в цель — это мы и меняем."),
    "moving": _five("מעבירים את התקציב ל-{to}.", "We are moving the budget to {to}.", "Nous déplaçons le budget vers {to}.",
                    "ننقل الميزانية إلى {to}.", "Бюджет переносим на: {to}."),
    "moving_open": _five("התקציב שלו לא יוצא כרגע. לאן הוא עובר נציג לכם לפני שהוא חוזר לעבוד.",
                         "Its budget is not being spent right now. We will show you where it moves before it goes back to work.",
                         "Son budget n'est pas dépensé pour l'instant. Nous vous montrerons où il va avant qu'il ne reparte.",
                         "ميزانيتها لا تُصرف حاليًا. سنعرض عليكم إلى أين تنتقل قبل أن تعود للعمل.",
                         "Её бюджет сейчас не расходуется. Куда он пойдёт, покажем вам до того, как он снова заработает."),
    "frame": _five("זה חלק רגיל מהעבודה: ההתחייבות שלנו היא היעד לשלושה חודשים, וקמפיין הוא כלי שמחליפים כשהוא לא מביא.",
                   "This is a normal part of the work: our commitment is the three-month target, and a campaign is a tool we replace when it does not deliver.",
                   "C'est une part normale du travail : notre engagement est l'objectif à trois mois, et une campagne est un outil que l'on remplace quand il ne donne rien.",
                   "هذا جزء عادي من العمل: التزامنا هو هدف الأشهر الثلاثة، والحملة أداة نستبدلها عندما لا تأتي بنتيجة.",
                   "Это обычная часть работы: наше обязательство — цель на три месяца, а кампания — инструмент, который мы меняем, когда он не даёт результата."),
    "negligence": _five("הקמפיין ״{name}״ רץ {days} ימים בלי להביא תוצאה לפני שעצרנו אותו, ובזמן הזה יצאו עליו כ-{spent}. היינו צריכים לעצור אותו מוקדם יותר. זו טעות שלנו, ואנחנו מתנצלים עליה.",
                        "The campaign \"{name}\" ran {days} days without a result before we stopped it, and about {spent} went out on it in that time. We should have stopped it earlier. That is our mistake, and we apologise for it.",
                        "La campagne « {name} » a tourné {days} jours sans résultat avant que nous l'arrêtions, et environ {spent} y sont passés. Nous aurions dû l'arrêter plus tôt. C'est notre erreur, et nous nous en excusons.",
                        "حملة \"{name}\" استمرت {days} يومًا دون نتيجة قبل أن نوقفها، وصُرف عليها خلال ذلك نحو {spent}. كان علينا إيقافها أبكر. هذا خطؤنا، ونعتذر عنه.",
                        "Кампания «{name}» шла {days} дней без результата, прежде чем мы её остановили, и за это время на неё ушло около {spent}. Мы должны были остановить её раньше. Это наша ошибка, и мы приносим за неё извинения."),
    "negligence_rule": _five("הכלל אצלנו: קמפיין שלא מביא תוצאה נעצר או משתנה תוך {limit} ימים. כאן עברנו אותו.",
                             "Our rule: a campaign that brings no result is stopped or changed within {limit} days. Here we went past it.",
                             "Notre règle : une campagne sans résultat est arrêtée ou modifiée sous {limit} jours. Ici, nous l'avons dépassée.",
                             "قاعدتنا: الحملة التي لا تأتي بنتيجة تُوقف أو تُعدَّل خلال {limit} يومًا. هنا تجاوزناها.",
                             "Наше правило: кампанию без результата останавливают или меняют в течение {limit} дней. Здесь мы его нарушили."),
    "watching": _five("הקמפיין ״{name}״ לא מביא תוצאה כבר {days} ימים (כ-{spent} עד עכשיו). אנחנו מחליטים עליו השבוע: לעצור או לשנות.",
                      "The campaign \"{name}\" has brought no result for {days} days (about {spent} so far). We are deciding on it this week: stop it or change it.",
                      "La campagne « {name} » ne donne aucun résultat depuis {days} jours (environ {spent} à ce jour). Nous décidons cette semaine : l'arrêter ou la modifier.",
                      "حملة \"{name}\" لا تأتي بنتيجة منذ {days} يومًا (نحو {spent} حتى الآن). نقرر بشأنها هذا الأسبوع: إيقافها أو تعديلها.",
                      "Кампания «{name}» не даёт результата уже {days} дней (около {spent} на сегодня). На этой неделе решаем: остановить или изменить."),
}


def _pick(table: dict, lang: str) -> str:
    return table.get(lang) or table["en"]


def _fill(text: str, entry: dict, lang: str) -> str:
    from core import client_language
    return (text.replace("{name}", str(entry.get("name") or "")).replace("{days}", str(entry.get("days", "")))
            .replace("{spent}", client_language.fmt_money(int(round(float(entry.get("spent") or 0) / 10.0)) * 10, lang))
            .replace("{clicks}", client_language.fmt_number(entry.get("clicks") or 0, lang, 0))
            .replace("{limit}", str(LEARNING_MAX_DAYS)))


def report(entry: dict, lang: str = "he") -> str:
    """One stopped campaign, as the client reads it. LEARNING: what it taught
    and where the budget moves — no apology. NEGLIGENCE: said plainly and
    apologised for. The kind comes from `judge`, never from the caller's taste."""
    lang = lang if lang in LANGS else "he"
    if entry.get("kind") == "negligence":
        return " ".join([_fill(_pick(T["negligence"], lang), entry, lang), _fill(_pick(T["negligence_rule"], lang), entry, lang)])
    learned = "learned_clicked" if int(entry.get("clicks") or 0) >= FEW_CLICKS else "learned_ignored"
    moving = (_pick(T["moving"], lang).replace("{to}", entry["moving_to"]) if entry.get("moving_to") else _pick(T["moving_open"], lang))
    return " ".join([_fill(_pick(T["learning"], lang), entry, lang), _fill(_pick(T[learned], lang), entry, lang), moving,
                     _pick(T["frame"], lang)])


def watching_line(entry: dict, lang: str = "he") -> str:
    return _fill(_pick(T["watching"], lang if lang in LANGS else "he"), entry, lang if lang in LANGS else "he")


def lines(client_id: int, lang: str = "he", today: date = None) -> list:
    """What the weekly summary says about campaigns that did not prove
    themselves. [] when there is nothing — and on an unreadable store."""
    try:
        now = recent(client_id, today)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: watch unreadable ({type(e).__name__})")
        return []
    return [report(e, lang) for e in now["closed"]] + [watching_line(e, lang) for e in now["watching"]]


def prompt_block(client_id: int) -> list:
    """`governance.campaign_verdicts` in every agent's data: the kind is
    decided here, and the agent speaks accordingly."""
    try:
        now = recent(client_id)
    except Exception:
        return []
    return ([{"campaign": e.get("name"), "kind": e.get("kind"), "days": e.get("days"), "spent_ils": e.get("spent"),
              "clicks": e.get("clicks"), "moving_to": e.get("moving_to") or ""} for e in now["closed"]]
            + [{"campaign": e.get("name"), "kind": "still_running_without_result", "days": e.get("days"), "spent_ils": e.get("spent")}
               for e in now["watching"]])
