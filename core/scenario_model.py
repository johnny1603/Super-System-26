"""The scenario model: the arithmetic of a campaign with every assumption visible
(2026-12-01, docs/SCENARIO-MODEL.md).

A client with no history asks "what will I get for this money?". The rules
(knowledge/client-governance.md §5, §9) correctly refuse a bare number — so
he got silence where he needed a decision. This module answers with the
calculation itself, not with a bolder guess:

    budget / cost per click              = clicks
    clicks x share that becomes enquiry  = enquiries
    enquiries x share that closes        = customers
    customers x order value x margin     = gross profit
    gross profit - budget - fee          = what is left

EVERY TERM CARRIES ITS BASIS (`basis.kind`, a required field, the same idea as
core/campaign_presentation):

    client     a figure the client gave us (order value, margin, budget, how
               many enquiries close)
    history    measured in the client's own account, the period and the
               figures named — always preferred
    benchmark  a NAMED external source: the one table in core/ads_benchmarks
               (United States accounts, said so every time), or Google's own
               Keyword Planner figures for Israel
    estimate   our own exposed assumption, said in those words, as a range

BREAK-EVEN COMES FIRST. It needs no benchmark and no assumption: it is
arithmetic on the client's own four numbers (`break_even`).

THREE SCENARIOS, NEVER ONE (`SCENARIOS`). `render` refuses a model that does
not carry all three, and each row says in words the assumptions that made it.

WHEN THE COST PER CLICK IS ONLY AN ASSUMPTION the model does not stall: it
adds a sensitivity table (the same chain at each cost per click) and says the
first two weeks of the campaign replace it with the client's real figure.

A SCENARIO IS NOT A TARGET. The text says so itself; targets still come only
after the learning period (core/target_inputs).

Money from the benchmark table is never used: it is US dollars. Only its
ratio (clicks that become an enquiry) enters the chain.
"""
import math

from core import ads_benchmarks

SERVICE_NAME = "scenario_model"
LANGS = ("he", "en", "fr", "ar", "ru")
KINDS = ("client", "history", "market", "benchmark", "estimate")
# market = Google's own figures for searches in ISRAEL (Keyword Planner) — not the American benchmark table
SCENARIOS = ("cautious", "central", "optimistic")
# OUR ASSUMPTIONS, exposed as such on every use (the owner's brief, 2026-12-01). Not market figures.
CPC_LADDER_ILS = {"optimistic": 8.0, "central": 12.0, "cautious": 20.0}
CLOSE_LADDER = {"cautious": 0.10, "central": 0.20, "optimistic": 0.30}
CAUTIOUS_CONVERSION_SHARE = 0.5     # the cautious row assumes half the benchmark's share of clicks that enquire
MIN_HISTORY_CLICKS = 100            # fewer clicks than this in the period is noise, not a cost per click
MIN_HISTORY_RESULTS = 5             # = core/campaign_presentation.MIN_HISTORY_RESULTS
HISTORY_DAYS = 30
PLANNER_SOURCE = "Google Keyword Planner"


class ScenarioIncomplete(Exception):
    """A scenario was about to be shown without something it must carry: .codes names each."""

    def __init__(self, codes: list):
        self.codes = list(codes)
        super().__init__("scenario model is missing: " + ", ".join(self.codes))


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


def _num(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


# ─── Break-even: arithmetic on the client's own figures ──────────────────────

def break_even(order_value, margin_pct, budget, fee=0):
    """How many sales a month cover the advertising budget and our fee.
    None when one of the client's four figures is missing or not positive."""
    value, margin, money, ours = _num(order_value), _num(margin_pct), _num(budget), _num(fee) or 0.0
    if not value or not margin or not money or value <= 0 or not 0 < margin < 100 or money <= 0 or ours < 0:
        return None
    per_sale = value * margin / 100
    cost = money + ours
    needed = cost / per_sale
    return {"order_value": value, "margin_pct": margin, "budget": money, "fee": ours, "profit_per_sale": round(per_sale, 2),
            "monthly_cost": round(cost, 2), "sales_needed": round(needed, 2), "whole_sales": int(math.ceil(needed - 1e-9)),
            "basis": {"kind": "client"}}


# ─── The three terms that are not the client's own ───────────────────────────

def _cpc(history: dict, planner: dict) -> dict:
    spend, clicks = _num((history or {}).get("cost")), _num((history or {}).get("clicks"))
    if spend and clicks and spend > 0 and clicks >= MIN_HISTORY_CLICKS:
        one = round(spend / clicks, 2)
        return {"values": {s: one for s in SCENARIOS},
                "basis": {"kind": "history", "period_days": HISTORY_DAYS, "spend": round(spend, 2), "clicks": int(clicks)}}
    low, high = _num((planner or {}).get("low_bid")), _num((planner or {}).get("high_bid"))
    if low and high and 0.05 <= low <= high:
        # low bid = optimistic, the middle of the range = central, high bid = cautious; tenths of a shekel, as shown
        return {"values": {"optimistic": round(low, 1), "central": round((low + high) / 2, 1), "cautious": round(high, 1)},
                "basis": {"kind": "market", "source": PLANNER_SOURCE, "market": "IL", "low_bid": round(low, 1), "high_bid": round(high, 1),
                          "monthly_searches": _num((planner or {}).get("monthly_searches")),
                          "keyword": str((planner or {}).get("keyword") or "")[:80], "at": str((planner or {}).get("at") or "")[:10]}}
    # why Google's market figure is not here, when that is worth telling the client (never a substitute phrase)
    note = str((planner or {}).get("reason") or "")
    return {"values": dict(CPC_LADDER_ILS), "basis": {"kind": "estimate", **({"note": note} if note in CPC_NOTES else {})}}


CPC_NOTES = ("phrases_not_priced", "phrase_format")
MAX_PHRASES = 5
MAX_PHRASE_WORDS = 4                # a longer "phrase" is a sentence, and a sentence is a bad search query


def search_phrases(sells: str) -> list:
    """What the client says it sells -> the search phrases we may ask Google
    about: the items the client separated (comma, semicolon, slash, new line),
    each kept only when it is short enough to be a search. NEVER a phrase the
    client did not give: nothing is rewritten, shortened or guessed. [] when
    the text holds no usable phrase — the client is then told what format helps."""
    import re
    out = []
    for part in re.split(r"[,;·|\n/،]+", str(sells or "")):
        phrase = " ".join(part.split()).strip(" .:-")
        if 2 <= len(phrase) <= 60 and len(phrase.split()) <= MAX_PHRASE_WORDS and phrase not in out:
            out.append(phrase)
    return out[:MAX_PHRASES]


def _conversion(history: dict, trade: str, order_value=None) -> dict:
    clicks, results = _num((history or {}).get("clicks")), _num((history or {}).get("conversions"))
    if clicks and results and clicks >= MIN_HISTORY_CLICKS and results >= MIN_HISTORY_RESULTS:
        one = results / clicks
        return {"values": {s: one for s in SCENARIOS},
                "basis": {"kind": "history", "period_days": HISTORY_DAYS, "clicks": int(clicks), "results": round(results, 1)}}
    found = ads_benchmarks.figure("conversion_rate", trade)
    # the benchmark is an average over every kind of purchase: stepped down by the size of the deal (ads_benchmarks.DEAL_BANDS)
    band = ads_benchmarks.deal_band(order_value)
    rate = found["value"] * band["share"]
    return {"values": {"cautious": rate * CAUTIOUS_CONVERSION_SHARE, "central": rate, "optimistic": rate},
            "basis": {"kind": "benchmark", "source": found["source"], "country": found["country"], "row": found["row"],
                      "row_label": found["row_label"], "value": found["value"], "band": band["key"], "band_share": band["share"],
                      "assumed": rate, "verify_by": found["verify_by"], "stale": found["stale"]}}


def _close(close_rate_pct) -> dict:
    stated = _num(close_rate_pct)
    if stated and 0 < stated <= 100:
        return {"values": {s: stated / 100 for s in SCENARIOS}, "basis": {"kind": "client"}}
    return {"values": dict(CLOSE_LADDER), "basis": {"kind": "estimate"}}


def _chain(budget, fee, per_sale, cpc, conversion, close) -> dict:
    clicks = budget / cpc
    enquiries = clicks * conversion
    customers = enquiries * close
    gross = customers * per_sale
    return {"cpc": cpc, "conversion": conversion, "close": close, "clicks": clicks, "enquiries": enquiries,
            "customers": customers, "gross_profit": gross, "net": gross - budget - fee}


def build(order_value, margin_pct, budget, fee=0, close_rate_pct=None, history: dict = None, planner: dict = None,
          trade: str = "", direct: bool = False, target: dict = None, pre_purchase: bool = False):
    """The whole model, or None when the client's own figures do not allow
    even a break-even. `direct` = the client sells online: a click that
    converts IS a sale, so there is no closing step."""
    even = break_even(order_value, margin_pct, budget, fee)
    if not even:
        return None
    if pre_purchase:
        # THE PRE-PURCHASE RULE (the owner, 2026-12-01): no keyword research and no account data before the
        # prospect connects their OWN Google Ads account. Whatever was passed in, it is not used.
        history, planner, target = None, None, None
    cpc, conversion = _cpc(history, planner), _conversion(history, trade, even["order_value"])
    close = {"values": {s: 1.0 for s in SCENARIOS}, "basis": {"kind": "client"}} if direct else _close(close_rate_pct)
    rows = {s: _chain(even["budget"], even["fee"], even["profit_per_sale"], cpc["values"][s], conversion["values"][s],
                      close["values"][s]) for s in SCENARIOS}
    sensitivity = []
    if cpc["basis"]["kind"] == "estimate":          # no real cost per click yet: the same chain at each assumed one
        for price in sorted(set(cpc["values"].values())):
            sensitivity.append(_chain(even["budget"], even["fee"], even["profit_per_sale"], price,
                                      conversion["values"]["central"], close["values"]["central"]))
    return {"break_even": even, "direct": bool(direct), "trade": str(trade or ""), "stage": "pre_purchase" if pre_purchase else "client",
            "terms": {"cpc": cpc["basis"], "conversion": conversion["basis"], "close": close["basis"]},
            "scenarios": rows, "sensitivity": sensitivity, "cpc_source": cpc["basis"]["kind"],
            # the agreed three-month account target this plan works toward ({"metric", "value"}), when there is one
            "target": target if isinstance(target, dict) and _num(target.get("value")) else None}


def problems(model: dict) -> list:
    """[] = it may be shown. Never one scenario, never a term without its basis."""
    if not isinstance(model, dict) or not model.get("break_even"):
        return ["break_even_missing"]
    out = []
    if tuple(s for s in SCENARIOS if s in (model.get("scenarios") or {})) != SCENARIOS:
        out.append("three_scenarios_required")
    for term in ("cpc", "conversion", "close"):
        basis = (model.get("terms") or {}).get(term) or {}
        if basis.get("kind") not in KINDS:
            out.append(f"basis_missing:{term}")
        elif basis["kind"] == "benchmark" and not str(basis.get("source") or "").strip():
            out.append(f"source_missing:{term}")
        elif basis["kind"] == "history" and not basis.get("period_days"):
            out.append(f"basis_incomplete:{term}")
    if (model.get("terms") or {}).get("cpc", {}).get("kind") == "estimate" and not model.get("sensitivity"):
        out.append("sensitivity_missing")
    if model.get("stage") == "pre_purchase" and {b.get("kind") for b in (model.get("terms") or {}).values()} & {"market", "history"}:
        out.append("pre_purchase_carries_account_data")
    return out


def before_purchase(order_value, margin_pct, budget, fee=0, trade: str = "", direct: bool = False):
    """What a PROSPECT may be shown: the break-even on their own four figures
    and the sensitivity table with our assumption labelled. Nothing else.
    Zero Google calls, no client's account used as an instrument for someone
    else: market data and the full scenarios arrive only after the prospect
    connects their own Google Ads account (`for_client`)."""
    return build(order_value, margin_pct, budget, fee=fee, trade=trade, direct=direct, pre_purchase=True)


# ─── Words ───────────────────────────────────────────────────────────────────

T = {
    "title": _five("כמה זה צריך להביא כדי להשתלם", "What it has to bring to be worth it", "Ce que cela doit rapporter pour être rentable",
                   "كم يجب أن يجلب ليكون مجديًا", "Сколько это должно принести, чтобы окупиться"),
    "even_title": _five("נקודת האיזון (חשבון על המספרים שלכם, לא הערכה):", "Break-even (arithmetic on your own figures, not an estimate):",
                        "Le seuil de rentabilité (un calcul sur vos propres chiffres, pas une estimation) :",
                        "نقطة التعادل (حساب على أرقامكم أنتم، لا تقدير):", "Точка безубыточности (расчёт по вашим цифрам, не оценка):"),
    "even": _five(
        "בתקציב פרסום של {budget} בחודש ובדמי ניהול של {fee}, ועם עסקה ממוצעת של {value} במרווח של {margin}%, כל עסקה משאירה {per}. צריך {needed} עסקאות בחודש כדי לא להפסיד.",
        "With an advertising budget of {budget} a month and a management fee of {fee}, and an average sale of {value} at a {margin}% margin, each sale leaves {per}. It takes {needed} sales a month not to lose money.",
        "Avec un budget publicitaire de {budget} par mois et des frais de gestion de {fee}, et une vente moyenne de {value} à {margin} % de marge, chaque vente laisse {per}. Il faut {needed} ventes par mois pour ne pas perdre d'argent.",
        "بميزانية إعلان {budget} شهريًا ورسوم إدارة {fee}، ومع صفقة متوسطة بقيمة {value} بهامش {margin}%، كل صفقة تُبقي {per}. تحتاجون {needed} صفقات شهريًا كي لا تخسروا.",
        "При рекламном бюджете {budget} в месяц и плате за ведение {fee}, при средней сделке {value} с маржой {margin}%, каждая сделка оставляет {per}. Чтобы не быть в минусе, нужно {needed} сделок в месяц."),
    "even_no_fee": _five(
        "בתקציב פרסום של {budget} בחודש, ועם עסקה ממוצעת של {value} במרווח של {margin}%, כל עסקה משאירה {per}. צריך {needed} עסקאות בחודש כדי לא להפסיד.",
        "With an advertising budget of {budget} a month, and an average sale of {value} at a {margin}% margin, each sale leaves {per}. It takes {needed} sales a month not to lose money.",
        "Avec un budget publicitaire de {budget} par mois, et une vente moyenne de {value} à {margin} % de marge, chaque vente laisse {per}. Il faut {needed} ventes par mois pour ne pas perdre d'argent.",
        "بميزانية إعلان {budget} شهريًا، ومع صفقة متوسطة بقيمة {value} بهامش {margin}%، كل صفقة تُبقي {per}. تحتاجون {needed} صفقات شهريًا كي لا تخسروا.",
        "При рекламном бюджете {budget} в месяц, при средней сделке {value} с маржой {margin}%, каждая сделка оставляет {per}. Чтобы не быть в минусе, нужно {needed} сделок в месяц."),
    "even_whole": _five("במספרים שלמים: {below} לא מכסה את ההוצאה, {whole} כן.", "In whole sales: {below} does not cover the cost, {whole} does.",
                        "En ventes entières : {below} ne couvre pas la dépense, {whole} oui.", "بأرقام صحيحة: {below} لا تغطي التكلفة، {whole} تغطيها.",
                        "В целых сделках: {below} не покрывает расход, {whole} покрывает."),
    "sc_title": _five("שלושה תרחישים לחודש. זה חשבון עם הנחות גלויות, לא תחזית:", "Three scenarios for a month. This is arithmetic with visible assumptions, not a forecast:",
                      "Trois scénarios pour un mois. C'est un calcul aux hypothèses visibles, pas une prévision :",
                      "ثلاثة سيناريوهات للشهر. هذا حساب بافتراضات ظاهرة، لا توقّع:", "Три сценария на месяц. Это расчёт с открытыми допущениями, а не прогноз:"),
    # THE COMMITMENT IS THE QUARTER, NOT THE CAMPAIGN (governance §5): said in fixed words wherever scenarios appear
    "frame_campaign": _five("זה תכנון לקמפיין הזה. ההתחייבות שלנו היא היעד לשלושה חודשים, והקמפיין הזה הוא אחד הכלים להגיע אליו.",
                            "This is the plan for this campaign. Our commitment is the three-month target, and this campaign is one of the tools for reaching it.",
                            "Ceci est le plan de cette campagne. Notre engagement est l'objectif à trois mois, et cette campagne est l'un des outils pour l'atteindre.",
                            "هذا تخطيط لهذه الحملة. التزامنا هو هدف الأشهر الثلاثة، وهذه الحملة إحدى الأدوات للوصول إليه.",
                            "Это план для этой кампании. Наше обязательство — цель на три месяца, а эта кампания — один из инструментов её достижения."),
    "frame_plan": _five("זה תכנון, לא התחייבות. ההתחייבות שלנו היא היעד לשלושה חודשים, והקמפיינים הם הכלים להגיע אליו.",
                        "This is a plan, not a commitment. Our commitment is the three-month target, and campaigns are the tools for reaching it.",
                        "Ceci est un plan, pas un engagement. Notre engagement est l'objectif à trois mois, et les campagnes sont les outils pour l'atteindre.",
                        "هذا تخطيط لا التزام. التزامنا هو هدف الأشهر الثلاثة، والحملات هي الأدوات للوصول إليه.",
                        "Это план, а не обязательство. Наше обязательство — цель на три месяца, а кампании — инструменты её достижения."),
    "contrib_leads_30d": _five("היעד שסיכמנו: {target} פניות בחודש. בתרחיש המרכזי התרומה של התכנון הזה ליעד: כ-{n} פניות בחודש.",
                               "The target we agreed: {target} enquiries a month. In the central scenario this plan contributes about {n} enquiries a month toward it.",
                               "L'objectif convenu : {target} demandes par mois. Dans le scénario central, ce plan y contribue pour environ {n} demandes par mois.",
                               "الهدف المتفق عليه: {target} استفسارًا شهريًا. في السيناريو الوسطي يساهم هذا التخطيط بنحو {n} استفسارًا شهريًا.",
                               "Согласованная цель: {target} заявок в месяц. В среднем сценарии вклад этого плана в неё — около {n} заявок в месяц."),
    "contrib_sales_30d": _five("היעד שסיכמנו: {target} מכירות בחודש. בתרחיש המרכזי התרומה של התכנון הזה ליעד: כ-{n} מכירות בחודש.",
                               "The target we agreed: {target} sales a month. In the central scenario this plan contributes about {n} sales a month toward it.",
                               "L'objectif convenu : {target} ventes par mois. Dans le scénario central, ce plan y contribue pour environ {n} ventes par mois.",
                               "الهدف المتفق عليه: {target} عملية بيع شهريًا. في السيناريو الوسطي يساهم هذا التخطيط بنحو {n} عملية بيع شهريًا.",
                               "Согласованная цель: {target} продаж в месяц. В среднем сценарии вклад этого плана в неё — около {n} продаж в месяц."),
    "contrib_none": _five("יעד לשלושה חודשים עוד לא סוכם, אז עוד אין מול מה למדוד את התרומה של התכנון הזה.",
                          "A three-month target has not been agreed yet, so there is nothing yet to measure this plan's contribution against.",
                          "Aucun objectif à trois mois n'a encore été convenu : il n'y a donc pas encore de repère pour mesurer la contribution de ce plan.",
                          "لم يُتفق بعد على هدف للأشهر الثلاثة، فلا يوجد بعد ما تُقاس به مساهمة هذا التخطيط.",
                          "Цель на три месяца ещё не согласована, поэтому вклад этого плана пока не с чем сравнить."),
    "rests": _five("על מה כל מספר נשען:", "What each number rests on:", "Sur quoi repose chaque chiffre :", "على ماذا يستند كل رقم:", "На чём основана каждая цифра:"),
    "cpc_name": _five("עלות לקליק", "cost per click", "coût par clic", "تكلفة النقرة", "стоимость клика"),
    "conv_name": _five("כמה מהקליקים הופכים לפנייה", "how many clicks become an enquiry", "combien de clics deviennent une demande",
                       "كم من النقرات تتحول إلى استفسار", "сколько кликов становятся заявкой"),
    "conv_name_direct": _five("כמה מהקליקים הופכים למכירה", "how many clicks become a sale", "combien de clics deviennent une vente",
                              "كم من النقرات تتحول إلى بيع", "сколько кликов становятся продажей"),
    "close_name": _five("כמה מהפניות נסגרות לעסקה", "how many enquiries close into a sale", "combien de demandes se concluent en vente",
                        "كم من الاستفسارات تنتهي بصفقة", "сколько заявок закрываются в сделку"),
    "b_history_cpc": _five("מהחשבון שלכם: {spend} על {clicks} קליקים ב-{days} הימים האחרונים", "from your own account: {spend} for {clicks} clicks in the last {days} days",
                           "de votre propre compte : {spend} pour {clicks} clics sur les {days} derniers jours",
                           "من حسابكم: {spend} مقابل {clicks} نقرة في آخر {days} يومًا", "из вашего аккаунта: {spend} за {clicks} кликов за последние {days} дней"),
    "b_history_conv": _five("מהחשבון שלכם: {results} מתוך {clicks} קליקים ב-{days} הימים האחרונים", "from your own account: {results} out of {clicks} clicks in the last {days} days",
                            "de votre propre compte : {results} sur {clicks} clics sur les {days} derniers jours",
                            "من حسابكم: {results} من أصل {clicks} نقرة في آخر {days} يومًا", "из вашего аккаунта: {results} из {clicks} кликов за последние {days} дней"),
    "b_planner": _five("נתון של גוגל על חיפושים בישראל לביטוי ״{keyword}״ ({source}, {date}): הצעות המחיר לראש העמוד נעות בין {low} ל-{high}{searches}. זו הצעת מחיר, לא מה שתשלמו בפועל",
                       "Google's own figure for searches in Israel for \"{keyword}\" ({source}, {date}): top-of-page bids run from {low} to {high}{searches}. This is a bid, not what you will actually pay",
                       "le chiffre de Google pour les recherches en Israël sur « {keyword} » ({source}, {date}) : les enchères de haut de page vont de {low} à {high}{searches}. C'est une enchère, pas ce que vous paierez réellement",
                       "رقم Google نفسه لعمليات البحث في إسرائيل عن \"{keyword}\" ({source}، {date}): عروض أعلى الصفحة تتراوح بين {low} و{high}{searches}. هذا عرض سعر، لا ما ستدفعونه فعلًا",
                       "данные самого Google по поиску в Израиле для «{keyword}» ({source}, {date}): ставки для верха страницы — от {low} до {high}{searches}. Это ставка, а не то, что вы заплатите на деле"),
    "b_searches": _five(", כ-{n} חיפושים בחודש", ", about {n} searches a month", ", environ {n} recherches par mois", "، نحو {n} عملية بحث شهريًا", ", около {n} поисковых запросов в месяц"),
    "market_replace": _five("השבועיים הראשונים של הקמפיין מחליפים את הצעות המחיר האלה בעלות לקליק האמיתית שלכם.",
                            "The first two weeks of the campaign replace these bids with your own real cost per click.",
                            "Les deux premières semaines de la campagne remplacent ces enchères par votre coût par clic réel.",
                            "أول أسبوعين من الحملة يستبدلان عروض الأسعار هذه بتكلفة النقرة الحقيقية لديكم.",
                            "Первые две недели кампании заменят эти ставки вашей реальной стоимостью клика."),
    "b_benchmark": _five("{rate}, {note} ({source}, {row})", "{rate}, {note} ({source}, {row})", "{rate}, {note} ({source}, {row})",
                         "{rate}، {note} ({source}، {row})", "{rate}, {note} ({source}, {row})"),
    "b_stale": _five("המקור הזה עבר את תאריך הבדיקה שלו ({date})", "this source is past its check date ({date})", "cette source a dépassé sa date de vérification ({date})",
                     "تجاوز هذا المصدر تاريخ مراجعته ({date})", "срок проверки этого источника истёк ({date})"),
    "b_client": _five("המספר שמסרתם לנו", "the figure you gave us", "le chiffre que vous nous avez donné", "الرقم الذي ذكرتموه لنا", "цифра, которую вы нам назвали"),
    "b_estimate_cpc": _five("הנחה שלנו, לא מדד מהשוק: אין עדיין נתונים מהחשבון שלכם", "our own assumption, not a market figure: there is no data from your account yet",
                            "notre propre hypothèse, pas un chiffre du marché : il n'y a pas encore de données de votre compte",
                            "افتراضنا نحن، لا مؤشر من السوق: لا توجد بيانات من حسابكم بعد", "наше допущение, а не рыночный показатель: данных из вашего аккаунта пока нет"),
    "b_phrases_not_priced": _five("לא קיבלנו הערכת מחיר לביטויים שלכם, אז זו הנחה שלנו ולא מדד מהשוק",
                                  "we did not get a price estimate for your phrases, so this is our own assumption and not a market figure",
                                  "nous n'avons pas obtenu d'estimation de prix pour vos expressions : c'est donc notre hypothèse, pas un chiffre du marché",
                                  "لم نحصل على تقدير سعر لعباراتكم، لذا هذا افتراضنا نحن لا مؤشر من السوق",
                                  "мы не получили оценки цены по вашим фразам, поэтому это наше допущение, а не рыночный показатель"),
    "b_phrase_format": _five("הנחה שלנו, לא מדד מהשוק. כדי לקבל מחיר שוק צריך ביטויי חיפוש קצרים: כתבו לנו מה אתם מוכרים כמו שמחפשים את זה, כמה ביטויים מופרדים בפסיקים (למשל: ארונות מטבח, נגר לבית)",
                             "our own assumption, not a market figure. A market price needs short search phrases: tell us what you sell the way people search for it, a few phrases separated by commas (for example: kitchen cabinets, home carpenter)",
                             "notre propre hypothèse, pas un chiffre du marché. Un prix de marché demande des expressions de recherche courtes : dites-nous ce que vous vendez comme on le cherche, quelques expressions séparées par des virgules (par exemple : meubles de cuisine, menuisier à domicile)",
                             "افتراضنا نحن، لا مؤشر من السوق. سعر السوق يحتاج عبارات بحث قصيرة: اكتبوا لنا ما تبيعونه كما يُبحث عنه، بضع عبارات مفصولة بفواصل (مثلًا: خزائن مطبخ، نجار منزلي)",
                             "наше допущение, а не рыночный показатель. Для рыночной цены нужны короткие поисковые фразы: напишите, что вы продаёте, так, как это ищут, — несколько фраз через запятую (например: кухонные шкафы, столяр на дом)"),
    "b_estimate_close": _five("הנחה שלנו, עד שתגידו לנו כמה מכל עשר פניות נסגרות אצלכם", "our own assumption, until you tell us how many of every ten enquiries close for you",
                              "notre propre hypothèse, jusqu'à ce que vous nous disiez combien de demandes sur dix se concluent chez vous",
                              "افتراضنا نحن، إلى أن تخبرونا كم من كل عشرة استفسارات تنتهي بصفقة لديكم",
                              "наше допущение, пока вы не скажете, сколько заявок из десяти у вас закрывается"),
    "name": {"cautious": _five("זהיר", "Cautious", "Prudent", "حذر", "Осторожный"),
             "central": _five("מרכזי", "Central", "Central", "وسطي", "Средний"),
             "optimistic": _five("אופטימי", "Optimistic", "Optimiste", "متفائل", "Оптимистичный")},
    "assume": _five("{name}: עלות לקליק {cpc}, {conv} מהקליקים הופכים לפנייה{half}, {close} מהפניות נסגרות.",
                    "{name}: cost per click {cpc}, {conv} of clicks become an enquiry{half}, {close} of enquiries close.",
                    "{name} : coût par clic {cpc}, {conv} des clics deviennent une demande{half}, {close} des demandes se concluent.",
                    "{name}: تكلفة النقرة {cpc}، {conv} من النقرات تصبح استفسارًا{half}، {close} من الاستفسارات تنتهي بصفقة.",
                    "{name}: стоимость клика {cpc}, {conv} кликов становятся заявкой{half}, {close} заявок закрываются."),
    "assume_direct": _five("{name}: עלות לקליק {cpc}, {conv} מהקליקים הופכים למכירה{half}.", "{name}: cost per click {cpc}, {conv} of clicks become a sale{half}.",
                           "{name} : coût par clic {cpc}, {conv} des clics deviennent une vente{half}.", "{name}: تكلفة النقرة {cpc}، {conv} من النقرات تصبح بيعًا{half}.",
                           "{name}: стоимость клика {cpc}, {conv} кликов становятся продажей{half}."),
    "half": _five(" (חצי מהשיעור שבתרחיש המרכזי)", " (half the central scenario's rate)", " (la moitié du taux du scénario central)",
                  " (نصف نسبة السيناريو الوسطي)", " (половина доли из среднего сценария)"),
    "result": _five("{clicks} קליקים, {enquiries} פניות, {customers} עסקאות, רווח גולמי {gross}. אחרי התקציב ודמי הניהול: {net}.",
                    "{clicks} clicks, {enquiries} enquiries, {customers} sales, gross profit {gross}. After the budget and the fee: {net}.",
                    "{clicks} clics, {enquiries} demandes, {customers} ventes, marge brute {gross}. Après le budget et les frais : {net}.",
                    "{clicks} نقرة، {enquiries} استفسارًا، {customers} صفقات، ربح إجمالي {gross}. بعد الميزانية والرسوم: {net}.",
                    "{clicks} кликов, {enquiries} заявок, {customers} сделок, валовая прибыль {gross}. После бюджета и платы за ведение: {net}."),
    "result_direct": _five("{clicks} קליקים, {customers} מכירות, רווח גולמי {gross}. אחרי התקציב ודמי הניהול: {net}.",
                           "{clicks} clicks, {customers} sales, gross profit {gross}. After the budget and the fee: {net}.",
                           "{clicks} clics, {customers} ventes, marge brute {gross}. Après le budget et les frais : {net}.",
                           "{clicks} نقرة، {customers} عملية بيع، ربح إجمالي {gross}. بعد الميزانية والرسوم: {net}.",
                           "{clicks} кликов, {customers} продаж, валовая прибыль {gross}. После бюджета и платы за ведение: {net}."),
    "plus": _five("נשארים כ-{amount}", "about {amount} is left", "il reste environ {amount}", "يبقى نحو {amount}", "остаётся около {amount}"),
    "minus": _five("הפסד של כ-{amount}", "a loss of about {amount}", "une perte d'environ {amount}", "خسارة بنحو {amount}", "убыток около {amount}"),
    "sens_title": _five("מה קורה אם קליק עולה יותר או פחות (שאר ההנחות כמו בתרחיש המרכזי):",
                        "What happens if a click costs more or less (the other assumptions as in the central scenario):",
                        "Que se passe-t-il si un clic coûte plus ou moins cher (les autres hypothèses comme dans le scénario central) :",
                        "ماذا يحدث إذا كلّفت النقرة أكثر أو أقل (بقية الافتراضات كما في السيناريو الوسطي):",
                        "Что будет, если клик окажется дороже или дешевле (остальные допущения — как в среднем сценарии):"),
    "pre_title": _five("מה יוצא בכל עלות לקליק. עלות הקליק כאן היא הנחה שלנו, לא נתון מהשוק:",
                       "What comes out at each cost per click. The cost per click here is our own assumption, not a market figure:",
                       "Ce que cela donne à chaque coût par clic. Le coût par clic est ici notre hypothèse, pas un chiffre du marché :",
                       "ما الذي ينتج عند كل تكلفة للنقرة. تكلفة النقرة هنا افتراضنا نحن، لا رقم من السوق:",
                       "Что получается при каждой стоимости клика. Стоимость клика здесь — наше допущение, а не рыночная цифра:"),
    "pre_rests": _five("שאר החשבון נשען על:", "The rest of the arithmetic rests on:", "Le reste du calcul repose sur :", "بقية الحساب يستند إلى:", "Остальной расчёт основан на:"),
    "pre_after": _five("נתוני שוק מגוגל ושלושה תרחישים מלאים מגיעים אחרי שמחברים את חשבון הפרסום שלכם. לפני החיבור איננו בודקים ביטויי חיפוש.",
                       "Market data from Google and three full scenarios come after your own advertising account is connected. We do not research search phrases before that.",
                       "Les données de marché de Google et trois scénarios complets arrivent une fois votre propre compte publicitaire connecté. Nous ne recherchons pas d'expressions avant cela.",
                       "بيانات السوق من Google وثلاثة سيناريوهات كاملة تأتي بعد ربط حسابكم الإعلاني. لا نبحث في عبارات البحث قبل ذلك.",
                       "Рыночные данные Google и три полных сценария появятся после подключения вашего рекламного аккаунта. До этого поисковые фразы мы не исследуем."),
    "sens": _five("ב-{cpc} לקליק: {clicks} קליקים בחודש, {customers} עסקאות, {net}.", "At {cpc} a click: {clicks} clicks a month, {customers} sales, {net}.",
                  "À {cpc} le clic : {clicks} clics par mois, {customers} ventes, {net}.", "عند {cpc} للنقرة: {clicks} نقرة شهريًا، {customers} صفقات، {net}.",
                  "При {cpc} за клик: {clicks} кликов в месяц, {customers} сделок, {net}."),
    "replace": _five("השבועיים הראשונים של הקמפיין מחליפים את הטבלה הזו בעלות לקליק האמיתית שלכם.",
                     "The first two weeks of the campaign replace this table with your own real cost per click.",
                     "Les deux premières semaines de la campagne remplacent ce tableau par votre coût par clic réel.",
                     "أول أسبوعين من الحملة يستبدلان هذا الجدول بتكلفة النقرة الحقيقية لديكم.",
                     "Первые две недели кампании заменят эту таблицу вашей реальной стоимостью клика."),
    "not_target": _five("תרחיש אינו יעד ואינו התחייבות. יעד מספרי נקבע רק אחרי תקופת הלמידה, על מה שנמדד אצלכם.",
                        "A scenario is not a target and not a commitment. A numeric target is set only after the learning period, on what was measured in your own business.",
                        "Un scénario n'est ni un objectif ni un engagement. Un objectif chiffré n'est fixé qu'après la période d'apprentissage, sur ce qui a été mesuré chez vous.",
                        "السيناريو ليس هدفًا ولا التزامًا. الهدف الرقمي يُحدَّد فقط بعد فترة التعلّم، على ما قيس لديكم.",
                        "Сценарий — не цель и не обязательство. Числовая цель ставится только после периода обучения, по тому, что измерено у вас."),
}


def _pick(table: dict, lang: str) -> str:
    return table.get(lang) or table["en"]


def _basis_text(term: str, basis: dict, lang: str, direct: bool) -> str:
    from core import client_language
    money = lambda v: client_language.fmt_money(round(float(v)), lang)                     # noqa: E731
    kind = basis["kind"]
    if kind == "client":
        return _pick(T["b_client"], lang)
    if kind == "history":
        key = "b_history_cpc" if term == "cpc" else "b_history_conv"
        return (_pick(T[key], lang).replace("{spend}", money(basis.get("spend") or 0)).replace("{clicks}", str(basis.get("clicks", "")))
                .replace("{results}", client_language.fmt_number(basis.get("results") or 0, lang, 0)).replace("{days}", str(basis["period_days"])))
    if kind == "market":
        precise = lambda v: client_language.fmt_money(round(float(v), 1), lang)            # noqa: E731
        searches = basis.get("monthly_searches")
        when = client_language.fmt_date(basis.get("at"), lang) if basis.get("at") else ""
        line = _pick(T["b_planner"], lang)
        if not when:
            line = line.replace(", {date}", "").replace("، {date}", "")
        return (line.replace("{keyword}", basis.get("keyword") or "").replace("{source}", basis["source"]).replace("{date}", when)
                .replace("{low}", precise(basis["low_bid"])).replace("{high}", precise(basis["high_bid"]))
                .replace("{searches}", _pick(T["b_searches"], lang).replace("{n}", client_language.fmt_number(searches, lang, 0)) if searches else ""))
    if kind == "benchmark":
        text = (_pick(T["b_benchmark"], lang).replace("{rate}", _pct(basis["value"], lang))
                .replace("{note}", _pick(ads_benchmarks.MARKET_NOTE, lang)).replace("{source}", basis["source"])
                .replace("{row}", basis.get("row_label") or ""))
        if basis.get("band") in ads_benchmarks.BAND_NOTE:
            text += ". " + _pick(ads_benchmarks.BAND_NOTE[basis["band"]], lang).replace("{rate}", _pct(basis["assumed"], lang))
        if basis.get("stale"):
            text += ". " + _pick(T["b_stale"], lang).replace("{date}", client_language.fmt_date(basis.get("verify_by"), lang))
        return text
    if term == "cpc" and basis.get("note") in CPC_NOTES:
        return _pick(T["b_" + basis["note"]], lang)
    return _pick(T["b_estimate_cpc" if term == "cpc" else "b_estimate_close"], lang)


def _pct(fraction, lang: str) -> str:
    from core import client_language
    value = float(fraction) * 100
    return client_language.fmt_number(value, lang, 0 if abs(value - round(value)) < 0.005 else 2) + "%"


def _count(value, lang: str) -> str:
    """A count as it is: whole when it is large, one decimal when a rounding would hide the answer."""
    from core import client_language
    value = float(value)
    return client_language.fmt_number(round(value), lang, 0) if value >= 10 else client_language.fmt_number(round(value, 1), lang, 1)


def _net(value, lang: str) -> str:
    from core import client_language
    amount = client_language.fmt_money(int(round(abs(float(value)) / 100.0)) * 100, lang)
    return _pick(T["plus" if value >= 0 else "minus"], lang).replace("{amount}", amount)


CONTEXTS = ("campaign", "plan")


def frame(model: dict, lang: str = "he", context: str = "plan") -> list:
    """What this output IS and IS NOT, in fixed words (governance §5), and what
    it is meant to contribute toward the agreed three-month target."""
    lang = lang if lang in LANGS else "he"
    from core import client_language
    out = [_pick(T["frame_campaign" if context == "campaign" else "frame_plan"], lang)]
    target = model.get("target") or {}
    central = (model.get("scenarios") or {}).get("central") or {}
    key = "contrib_" + str(target.get("metric") or "")
    if key in T and central:
        n = central["customers"] if target["metric"] == "sales_30d" else central["enquiries"]
        out.append(_pick(T[key], lang).replace("{target}", client_language.fmt_number(target["value"], lang)).replace("{n}", _count(n, lang)))
    else:
        out.append(_pick(T["contrib_none"], lang))
    return out


def render(model: dict, lang: str = "he", context: str = "plan") -> dict:
    """{"title", "break_even": [lines], "scenarios": [lines], "text"} in the
    client's language — or ScenarioIncomplete. The text has passed
    core/client_speech (§9: "cost per click", never the abbreviation)."""
    from core import client_language, client_speech
    lang = lang if lang in LANGS else "he"
    missing = problems(model)
    if missing:
        raise ScenarioIncomplete(missing)
    money = lambda v: client_language.fmt_money(round(float(v)), lang)                     # noqa: E731
    even, direct = model["break_even"], model["direct"]
    first = [_pick(T["even_title"], lang),
             (_pick(T["even" if even["fee"] else "even_no_fee"], lang).replace("{budget}", money(even["budget"]))
              .replace("{fee}", money(even["fee"])).replace("{value}", money(even["order_value"]))
              .replace("{margin}", client_language.fmt_number(even["margin_pct"], lang)).replace("{per}", money(even["profit_per_sale"]))
              .replace("{needed}", client_language.fmt_number(even["sales_needed"], lang, 1)))]
    if even["whole_sales"] > 1 and even["sales_needed"] != even["whole_sales"]:
        first.append(_pick(T["even_whole"], lang).replace("{below}", str(even["whole_sales"] - 1)).replace("{whole}", str(even["whole_sales"])))
    terms = model["terms"]
    if model.get("stage") == "pre_purchase":
        # the prospect reads their own arithmetic and the labelled table — no scenarios, no market data
        second = [_pick(T["pre_title"], lang)]
        second += ["• " + (_pick(T["sens"], lang).replace("{cpc}", money(r["cpc"])).replace("{clicks}", _count(r["clicks"], lang))
                           .replace("{customers}", _count(r["customers"], lang)).replace("{net}", _net(r["net"], lang)))
                   for r in model["sensitivity"]]
        second.append(_pick(T["pre_rests"], lang))
        rest = [("conversion", "conv_name_direct" if direct else "conv_name")] + ([] if direct else [("close", "close_name")])
        for term, name in rest:
            line = f"• {_pick(T[name], lang)}: {_basis_text(term, terms[term], lang, direct)}"
            if term == "close":
                line += f" ({_pct(model['scenarios']['central']['close'], lang)})"
            second.append(line + ".")
        second += [_pick(T["pre_after"], lang), _pick(T["frame_plan"], lang), _pick(T["not_target"], lang)]
        text = "\n".join(first + [""] + second)
        found = client_speech.problems(text, lang)
        if found:
            raise ScenarioIncomplete(["language: " + "; ".join(client_speech.problem_lines(found))])
        return {"title": _pick(T["title"], lang), "break_even": first, "scenarios": second, "text": text,
                "cpc_source": model["cpc_source"], "basis": {k: v["kind"] for k, v in terms.items()}, "stage": "pre_purchase"}
    names = [("cpc", "cpc_name"), ("conversion", "conv_name_direct" if direct else "conv_name")] + ([] if direct else [("close", "close_name")])
    second = frame(model, lang, context) + [_pick(T["sc_title"], lang), _pick(T["rests"], lang)]
    second += [f"• {_pick(T[name], lang)}: {_basis_text(term, terms[term], lang, direct)}." for term, name in names]
    halved = terms["conversion"]["kind"] == "benchmark"
    for s in SCENARIOS:
        row = model["scenarios"][s]
        second.append((_pick(T["assume_direct" if direct else "assume"], lang).replace("{name}", _pick(T["name"][s], lang))
                       .replace("{cpc}", client_language.fmt_money(round(float(row["cpc"]), 1), lang)).replace("{conv}", _pct(row["conversion"], lang))
                       .replace("{half}", _pick(T["half"], lang) if halved and s == "cautious" else "")
                       .replace("{close}", _pct(row["close"], lang))))
        second.append("  " + (_pick(T["result_direct" if direct else "result"], lang).replace("{clicks}", _count(row["clicks"], lang))
                              .replace("{enquiries}", _count(row["enquiries"], lang)).replace("{customers}", _count(row["customers"], lang))
                              .replace("{gross}", money(int(round(row["gross_profit"] / 100.0)) * 100)).replace("{net}", _net(row["net"], lang))))
    if model["sensitivity"]:
        second.append(_pick(T["sens_title"], lang))
        second += ["• " + (_pick(T["sens"], lang).replace("{cpc}", money(r["cpc"])).replace("{clicks}", _count(r["clicks"], lang))
                           .replace("{customers}", _count(r["customers"], lang)).replace("{net}", _net(r["net"], lang)))
                   for r in model["sensitivity"]]
        second.append(_pick(T["replace"], lang))
    elif terms["cpc"]["kind"] == "market":
        second.append(_pick(T["market_replace"], lang))
    second.append(_pick(T["not_target"], lang))
    text = "\n".join(first + [""] + second)
    found = client_speech.problems(text, lang)
    if found:
        raise ScenarioIncomplete(["language: " + "; ".join(client_speech.problem_lines(found))])
    return {"title": _pick(T["title"], lang), "break_even": first, "scenarios": second, "text": text,
            "cpc_source": model["cpc_source"], "basis": {k: v["kind"] for k, v in terms.items()}}


# ─── For one client ──────────────────────────────────────────────────────────

def _inputs(client_id: int) -> dict:
    from core import target_inputs
    return target_inputs.recorded(client_id)


def _history(client_id: int) -> dict:
    from core import campaign_presentation
    return campaign_presentation.history(client_id)


def _fee(client_id: int):
    from core import admin_service
    return _num((admin_service.get_client_admin(client_id) or {}).get("monthly_fee"))


def _trade(client_id: int) -> str:
    from core import domain_key
    return (domain_key.of(client_id) or {}).get("domain") or ""


def _direct(client_id: int) -> bool:
    from core import target_inputs
    return target_inputs.result_kind(target_inputs._conversion(client_id)) == "sales"


_planner_cache = {}                 # (client_id, phrase) -> (time, figures): the read costs two Google Ads operations
PLANNER_CACHE_S = 24 * 3600
PLANNER_RETRY_S = 3600              # a refusal or an empty answer is not asked again for an hour


def _planner_read(client_id: int, phrases: list) -> dict:
    from agents.google_ads_agent import keyword_planner_figures
    return keyword_planner_figures(client_id, phrases)


def _planner(client_id: int, sells: str = "") -> dict:
    """Google's market figures for what this client sells (Keyword Planner,
    Israel, Hebrew), for the client's OWN phrases only (`search_phrases`).
    Figures, or {"reason": ...} — "phrase_format" when the recorded text holds
    no usable search phrase, "phrases_not_priced" when Google priced none of
    them. A reason is never replaced by another phrase's price: the model then
    says the cost per click is our assumption and shows the sensitivity table.
    {} when nothing is recorded at all."""
    import time
    if not " ".join(str(sells or "").split()):
        return {}
    phrases = search_phrases(sells)
    if not phrases:
        return {"reason": "phrase_format"}
    key = (int(client_id), "|".join(phrases))
    hit = _planner_cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    found = _planner_read(client_id, phrases) or {}
    figures = found if found.get("low_bid") and found.get("high_bid") else {"reason": str(found.get("reason") or "no_figures")}
    if "reason" in figures:
        print(f"[{SERVICE_NAME}] client {client_id}: no market cost per click ({figures['reason']})")
    _planner_cache[key] = (time.time() + (PLANNER_RETRY_S if "reason" in figures else PLANNER_CACHE_S), figures)
    return figures


def _target(client_id: int, direct: bool):
    """The agreed three-month account target this client's plans work toward:
    sales for a store, enquiries otherwise. None when nothing was agreed."""
    from core import quarter_goals
    metric = "sales_30d" if direct else "leads_30d"
    for row in (quarter_goals.agreed(client_id) or {}).get("targets") or []:
        if row.get("metric") == metric and _num(row.get("target")):
            return {"metric": metric, "value": _num(row["target"])}
    return None


def _safe(read, client_id: int, default=None):
    try:
        return read(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: {getattr(read, '__name__', 'read')} unreadable ({type(e).__name__})")
        return default


def for_client(client_id: int, budget=None, planner: dict = None):
    """The model from what is ON RECORD for this client, or None when the
    order value, the margin or the budget is not: nothing is assumed in their
    place (core/target_inputs asks for them). `budget` overrides the recorded
    monthly budget with the campaign's own."""
    stored = _safe(_inputs, client_id, {}) or {}
    money = _num(budget) or _num(stored.get("budget_ils"))
    if planner is None and break_even(stored.get("order_value_ils"), stored.get("margin_pct"), money):
        # only once a model can be built at all: the read spends Google Ads operations
        try:
            planner = _planner(client_id, stored.get("sells") or "")
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: market cost per click unreadable ({type(e).__name__})")
            planner = {}
    direct = bool(_safe(_direct, client_id, False))
    try:
        target = _target(client_id, direct)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: agreed target unreadable ({type(e).__name__})")
        target = None
    return build(stored.get("order_value_ils"), stored.get("margin_pct"), money, fee=_safe(_fee, client_id) or 0,
                 close_rate_pct=stored.get("close_rate_pct"), history=_safe(_history, client_id, {}) or {}, planner=planner,
                 trade=_safe(_trade, client_id, "") or "", direct=direct, target=target)


def text_for_client(client_id: int, lang: str = "he", budget=None, context: str = "campaign") -> str:
    """The rendered scenario for a card or a page; "" when it cannot be built
    or does not pass. Never raises."""
    try:
        model = for_client(client_id, budget)
        return render(model, lang, context)["text"] if model else ""
    except ScenarioIncomplete as e:
        print(f"[{SERVICE_NAME}] client {client_id}: scenario not shown — {e}")
        return ""
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: scenario failed ({type(e).__name__})")
        return ""
