"""Keyword ideas on request, in the paid-search specialist's chat (2026-12-02).

"תבדוק לי מילים לקמפיין מתנות" had no answer: the volumes service prices
phrases we already hold, and discovery was missing. Now the specialist names
the seed words, CODE asks Google Keyword Planner live through the client's
own account (agents/google_ads_agent.keyword_ideas), and CODE writes what the
client reads. The model never writes a volume, a cost or the list.

TWO HONESTY RULES, both in code:

- NO DATA IS SAID AS NO DATA. A phrase Google returned no figure for — on
  2026-12-02 several did, "נעלי כלה בעיצוב אישי" among them — is listed under
  its own heading as having no data. Nothing is estimated in its place, and
  the two lists cannot be mistaken for each other.
- A FAILED CALL IS SAID AS FAILED. Google refusing, the call not completing,
  our own daily guard stopping it: each has its own sentence, and none of
  them shows a figure.

Every cost is labelled with the currency READ from the account and is never
converted. When the currency could not be read there is no cost at all.
All text in five languages; governance §9 wording ("עלות לקליק", never the
abbreviation; no service name, no platform enum).
"""
SERVICE_NAME = "keyword_ideas"
LANGS = ("he", "en", "fr", "ar", "ru")
MAX_SEEDS = 5
MAX_SHOWN = 12
SYMBOL = {"ILS": "₪"}


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


TEXT = {
    "head": _five("שאלתי את גוגל עכשיו (ישראל, חיפושים בעברית) על: {seeds}.",
                  "I asked Google just now (Israel, searches in Hebrew) about: {seeds}.",
                  "Je viens d'interroger Google (Israël, recherches en hébreu) sur : {seeds}.",
                  "سألت غوغل الآن (إسرائيل، عمليات البحث بالعبرية) عن: {seeds}.",
                  "Я только что спросил Google (Израиль, поиск на иврите) про: {seeds}."),
    "found": _five("מה שגוגל החזירה עם נתונים:", "What Google returned with data:", "Ce que Google a renvoyé avec des données :",
                   "ما أعادته غوغل مع بيانات:", "Что Google вернула с данными:"),
    "volume": _five("כ-{n} חיפושים בחודש", "about {n} searches a month", "environ {n} recherches par mois", "نحو {n} عملية بحث شهريًا",
                    "около {n} поисков в месяц"),
    "no_volume": _five("אין נתון חיפושים", "no search count", "pas de nombre de recherches", "لا يوجد عدد بحث", "нет числа поисков"),
    "price_range": _five("עלות לקליק משוערת {low} עד {high}", "estimated cost per click {low} to {high}", "coût par clic estimé {low} à {high}",
                         "تكلفة النقرة التقديرية من {low} إلى {high}", "ориентировочная стоимость клика от {low} до {high}"),
    "price_one": _five("עלות לקליק משוערת כ-{low}", "estimated cost per click about {low}", "coût par clic estimé environ {low}",
                       "تكلفة النقرة التقديرية نحو {low}", "ориентировочная стоимость клика около {low}"),
    "no_price": _five("אין הערכת מחיר", "no price estimate", "pas d'estimation de prix", "لا يوجد تقدير للسعر", "нет оценки цены"),
    "no_data": _five("אין נתונים מגוגל לביטויים האלה. זו לא הערכה שלנו, פשוט לא חזר נתון:",
                     "Google has no data for these phrases. This is not our estimate; no figure came back:",
                     "Google n'a pas de données pour ces expressions. Ce n'est pas notre estimation : aucun chiffre n'est revenu :",
                     "لا توجد لدى غوغل بيانات لهذه العبارات. هذا ليس تقديرًا منا؛ لم يرجع أي رقم:",
                     "У Google нет данных по этим фразам. Это не наша оценка: цифры не вернулись:"),
    "nothing": _five("גוגל ענתה, אבל בלי אף ביטוי עם נתונים.", "Google answered, but with no phrase that has data.",
                     "Google a répondu, mais sans aucune expression avec des données.", "أجابت غوغل، لكن دون أي عبارة لها بيانات.",
                     "Google ответила, но без единой фразы с данными."),
    "foot": _five("אלה הערכות של גוגל, נקראו ב-{when}. המחיר הוא הערכה למקום בראש העמוד, לא מה שמשלמים בפועל.",
                  "These are Google's estimates, read on {when}. The price is an estimate for the top of the page, not what is actually paid.",
                  "Ce sont des estimations de Google, lues le {when}. Le prix est une estimation pour le haut de la page, pas ce qui est réellement payé.",
                  "هذه تقديرات غوغل، قُرئت في {when}. السعر تقدير لأعلى الصفحة، وليس ما يُدفع فعليًا.",
                  "Это оценки Google, прочитаны {when}. Цена — оценка для верха страницы, а не то, что платят на деле."),
    "currency": _five("המחירים ב-{code}, המטבע שחשבון הפרסום שלכם מדווח בו. לא המרנו אותם.",
                      "The prices are in {code}, the currency your advertising account reports in. We did not convert them.",
                      "Les prix sont en {code}, la devise de votre compte publicitaire. Nous ne les avons pas convertis.",
                      "الأسعار بعملة {code}، وهي عملة حسابكم الإعلاني. لم نحوّلها.",
                      "Цены в {code} — валюте вашего рекламного аккаунта. Мы их не пересчитывали."),
    "currency_unread": _five("לא הצלחנו לקרוא באיזה מטבע החשבון מדווח, אז אין כאן מחירים בכלל.",
                             "We could not read which currency the account reports in, so no prices are shown at all.",
                             "Nous n'avons pas pu lire la devise du compte : aucun prix n'est donc affiché.",
                             "لم نتمكن من قراءة عملة الحساب، لذلك لا تظهر أي أسعار.",
                             "Не удалось прочитать валюту аккаунта, поэтому цен здесь нет вовсе."),
    "more": _five("ויש עוד {n} ביטויים שלא הצגתי כאן.", "And {n} more phrases I did not list here.", "Et {n} autres expressions non listées ici.",
                  "وهناك {n} عبارات أخرى لم أدرجها هنا.", "И ещё {n} фраз, которые я здесь не перечислил."),
    "refused": _five("שאלתי את גוגל עכשיו והבדיקה נכשלה, אז אין לי נתונים להציג. מספרים בלי מקור לא אתן.",
                     "I asked Google just now and the check failed, so I have no data to show. I will not give numbers without a source.",
                     "Je viens d'interroger Google et la vérification a échoué : je n'ai donc aucune donnée à montrer. Je ne donnerai pas de chiffres sans source.",
                     "سألت غوغل الآن وفشل الفحص، لذلك لا بيانات لدي لعرضها. لن أعطي أرقامًا بلا مصدر.",
                     "Я только что спросил Google, и проверка не удалась, поэтому показать нечего. Цифр без источника не дам."),
    "not_sent": _five("הבדיקה לא יצאה לגוגל: הגענו היום למגבלת הבדיקות שלנו. אפשר לנסות שוב מחר. אין לי נתונים להציג.",
                      "The check did not go out to Google: we reached our own limit of checks for today. It can be tried again tomorrow. I have no data to show.",
                      "La vérification n'est pas partie vers Google : nous avons atteint notre limite de vérifications pour aujourd'hui. On peut réessayer demain. Je n'ai aucune donnée à montrer.",
                      "لم يُرسل الفحص إلى غوغل: بلغنا حدّنا من الفحوص لهذا اليوم. يمكن المحاولة غدًا. لا بيانات لدي لعرضها.",
                      "Проверка не ушла в Google: мы достигли своего лимита проверок на сегодня. Можно повторить завтра. Показать нечего."),
    "not_connected": _five("כדי לבדוק מילים מול גוגל צריך חשבון Google Ads מחובר, עם חשבון פרסום נבחר. כרגע אין, אז אין לי נתונים להציג.",
                           "To check words with Google I need a connected Google Ads account with an advertising account chosen. There is none right now, so I have no data to show.",
                           "Pour vérifier des mots auprès de Google, il faut un compte Google Ads connecté, avec un compte publicitaire choisi. Il n'y en a pas pour l'instant : aucune donnée à montrer.",
                           "للتحقق من الكلمات لدى غوغل أحتاج حساب Google Ads مرتبطًا مع حساب إعلاني مختار. لا يوجد الآن، لذلك لا بيانات لعرضها.",
                           "Чтобы проверить слова в Google, нужен подключённый аккаунт Google Ads с выбранным рекламным аккаунтом. Сейчас его нет, показать нечего."),
}

# The prompt half: what the specialist sets, and that it writes none of the figures
FIELD = ', "keyword_ideas": {"seeds": []}'
RULE = """

KEYWORD IDEAS ON REQUEST — THE ONE LOOKUP YOU CAN START. When the client asks you to check, find or
suggest search words for a campaign, a product or an occasion (any phrasing: "תבדוק לי מילים לקמפיין
מתנות", "אילו מילים מחפשים על נעלי כלה"), set "keyword_ideas": {"seeds": [...]} to 1-5 short seed
phrases in the language people search in, taken from what they asked about, and put ONE short holding
line in "reply". Code asks Google live through the client's own account and writes the answer the
client reads. You never write a search volume, a cost or a list of ideas yourself, and a phrase with no
data is reported as having no data, never estimated. This is for paid search. Organic keyword research
is Uri's: never start it and never present it."""


def t(key: str, lang: str, **values) -> str:
    table = TEXT[key]
    text = table.get(lang) or table["he"]
    return text.format(**values) if values else text


def seeds_of(raw) -> list:
    """The model's `keyword_ideas` → at most MAX_SEEDS clean seed phrases."""
    words = raw.get("seeds") if isinstance(raw, dict) else None
    out = []
    for w in words if isinstance(words, list) else []:
        w = " ".join(str(w or "").split())[:80]
        if len(w) >= 2 and w not in out:
            out.append(w)
    return out[:MAX_SEEDS]


def _money(value, currency: str, lang: str) -> str:
    from core import client_language
    number = client_language.fmt_number(round(float(value), 1), lang)
    symbol = SYMBOL.get(currency)
    if symbol:
        return f"{number} {symbol}" if lang in ("fr", "ru") else f"{symbol}{number}"
    return f"{number} {currency}"                      # another currency: its code, written out, never a shekel sign


def _row(idea: dict, currency: str, lang: str) -> str:
    from core import client_language
    searches = idea.get("monthly_searches")
    volume = t("volume", lang, n=client_language.fmt_number(searches, lang, 0)) if isinstance(searches, int) and searches > 0 else t("no_volume", lang)
    low, high = idea.get("low_bid"), idea.get("high_bid")
    if not currency or not (low or high):
        price = t("no_price", lang)
    elif low and high and low != high:
        price = t("price_range", lang, low=_money(min(low, high), currency, lang), high=_money(max(low, high), currency, lang))
    else:
        price = t("price_one", lang, low=_money(low or high, currency, lang))
    return f"• {idea.get('keyword', '')}: {volume} · {price}"


def render(answer: dict, lang: str = "he", zone: str = None) -> str:
    """What the client reads, built from the answer of
    google_ads_agent.keyword_ideas and from nothing else."""
    from core import clock
    lang = lang if lang in LANGS else "he"
    state = (answer or {}).get("state")
    if state != "answered":
        return t(state if state in ("not_sent", "not_connected") else "refused", lang)
    seeds = ", ".join(answer.get("seeds") or [])
    ideas = sorted(answer.get("ideas") or [], key=lambda i: -(i.get("monthly_searches") or 0))
    currency = str(answer.get("currency") or "")
    lines = [t("head", lang, seeds=seeds), ""]
    if ideas:
        lines.append(t("found", lang))
        lines += [_row(i, currency, lang) for i in ideas[:MAX_SHOWN]]
        if len(ideas) > MAX_SHOWN:
            lines.append(t("more", lang, n=len(ideas) - MAX_SHOWN))
    else:
        lines.append(t("nothing", lang))
    no_data = [w for w in answer.get("no_data") or [] if w]
    if no_data:
        lines += ["", t("no_data", lang)] + [f"• {w}" for w in no_data[:MAX_SHOWN]]
    when = clock.stamp(answer.get("at"), lang, zone or clock.DEFAULT_ZONE)
    lines += ["", t("foot", lang, when=when or "—")]
    if not currency:
        lines.append(t("currency_unread", lang))
    elif currency not in SYMBOL:
        lines.append(t("currency", lang, code=currency))
    return "\n".join(lines)
