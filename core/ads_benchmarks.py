"""THE table of external advertising benchmarks (2026-12-01, docs/SCENARIO-MODEL.md).

ONE named source. Its figures are stored HERE as data, with the source and the
date, and nowhere else; nothing in the system may average several
publications into a number with no provenance (tests/test_scenario_model.py
fails on a second source).

WHAT THIS TABLE IS NOT: an Israeli market figure. These are accounts in the
UNITED STATES, priced in US DOLLARS. Every use says so (`MARKET_NOTE`), and
the money figures are kept in dollars and never converted: a dollar cost per
click is not what a click costs in Israel, so the scenario model
(core/scenario_model) takes only the RATIO from here (the share of clicks that
become an enquiry) and never a price.

The figures were given by the owner on 2026-12-01 from the publication. Only
the cells he gave are stored: a missing cell is None, never filled in from
memory. `stale()` turns True after `VERIFY_BY`; a stale table is still
labelled, and its user says it is past its check date.
"""
from datetime import date

SOURCE = "WordStream by LocaliQ, Google Ads benchmarks, 2026 edition"
COVERS = "23 industries, search campaigns, accounts in the United States"
COUNTRY = "US"
CURRENCY = "USD"
RECORDED = "2026-12-01"
VERIFY_BY = "2027-06-30"
ALL = "all_industries"

# ctr and conversion_rate are fractions; cpc and cpl are US dollars. None = the cell was not given.
ROWS = {
    ALL: {"label": "all industries", "ctr": 0.0664, "cpc": 5.42, "conversion_rate": 0.0818, "cpl": 66.69},
    "home_improvement": {"label": "Home & Home Improvement", "ctr": 0.0647, "cpc": None, "conversion_rate": None, "cpl": None},
    "furniture": {"label": "Furniture", "ctr": None, "cpc": None, "conversion_rate": None, "cpl": 121.51},
}
# Which rows a trade (core/domain_key slug) reads. A trade not listed reads the all-industry row only.
TRADES = {"carpentry": ("home_improvement", "furniture")}

MARKET_NOTE = {
    "he": "ממוצע של חשבונות בארצות הברית, לא נתון מהשוק הישראלי",
    "en": "an average of accounts in the United States, not an Israeli market figure",
    "fr": "une moyenne de comptes aux États-Unis, pas un chiffre du marché israélien",
    "ar": "متوسط حسابات في الولايات المتحدة، وليس رقمًا من السوق الإسرائيلي",
    "ru": "среднее по аккаунтам в США, а не показатель израильского рынка",
}

# ─── The deal-value scale on the share of clicks that enquire ────────────────
# OUR RULE, NOT THE SOURCE'S (the owner's ruling, 2026-12-01). The benchmark's conversion rate is an average over
# every kind of purchase. A 300-shekel product and an 8,000-shekel custom job do not convert alike: the more a deal
# costs, the more it is a considered purchase (people compare, consult at home, measure), and the smaller the share of
# clicks that enquire right away. So the rate is stepped DOWN by the average deal value, for any business:
#   - `up_to_ils` is the average deal value in shekels (the client's own figure); None = no upper limit;
#   - `share` multiplies the benchmark rate. The steps are OUR ASSUMPTION — no publication gives them — and the
#     basis line the client reads says so (`BAND_NOTE`). They are replaced by the client's own measured rate the
#     moment the account has one (core/scenario_model: history comes first).
DEAL_BANDS = (
    {"key": "fast", "up_to_ils": 500, "share": 1.0,
     "why": "a low-value purchase is decided quickly, often in one visit: the benchmark average stands"},
    {"key": "considered", "up_to_ils": 3000, "share": 0.6,
     "why": "a mid-value purchase is compared with alternatives before anyone enquires: fewer clicks enquire"},
    {"key": "high_value", "up_to_ils": None, "share": 0.35,
     "why": "a high-value job is weighed over time, discussed at home and measured: far fewer clicks enquire"},
)
BAND_NOTE = {
    "fast": {"he": "עסקה בגודל הזה היא החלטה מהירה, אז השארנו את הממוצע כמו שהוא",
             "en": "a sale of this size is a quick decision, so we kept the average as it is",
             "fr": "une vente de ce montant est une décision rapide, nous avons donc gardé la moyenne telle quelle",
             "ar": "صفقة بهذا الحجم قرار سريع، لذلك أبقينا المتوسط كما هو",
             "ru": "сделка такого размера — быстрое решение, поэтому мы оставили среднее как есть"},
    "considered": {"he": "עסקה בגודל הזה לא נסגרת בביקור אחד, אז הנחנו שיעור נמוך מהממוצע: {rate}",
                   "en": "a sale of this size is not decided in one visit, so we assumed a rate below the average: {rate}",
                   "fr": "une vente de ce montant ne se décide pas en une visite, nous avons donc supposé un taux inférieur à la moyenne : {rate}",
                   "ar": "صفقة بهذا الحجم لا تُحسم في زيارة واحدة، لذلك افترضنا نسبة أقل من المتوسط: {rate}",
                   "ru": "сделка такого размера не решается за один визит, поэтому мы приняли долю ниже средней: {rate}"},
    "high_value": {"he": "עסקה בגודל הזה נשקלת לאורך זמן, אז הנחנו שיעור נמוך יותר מהממוצע: {rate}",
                   "en": "a sale of this size is weighed over time, so we assumed a lower rate than the average: {rate}",
                   "fr": "une vente de ce montant se mûrit dans le temps, nous avons donc supposé un taux plus bas que la moyenne : {rate}",
                   "ar": "صفقة بهذا الحجم تُدرس على مدى وقت، لذلك افترضنا نسبة أدنى من المتوسط: {rate}",
                   "ru": "сделку такого размера обдумывают долго, поэтому мы приняли долю заметно ниже средней: {rate}"},
}


def deal_band(order_value_ils) -> dict:
    """The band an average deal value falls in. The last band has no upper limit."""
    value = float(order_value_ils or 0)
    for band in DEAL_BANDS:
        if band["up_to_ils"] is None or value <= band["up_to_ils"]:
            return dict(band)
    return dict(DEAL_BANDS[-1])


def stale(today: date = None) -> bool:
    return (today or date.today()).isoformat() > VERIFY_BY


def figure(metric: str, trade: str = "") -> dict:
    """The stored figure for a metric: the trade's own row when that cell was
    given, else the all-industry row. {} when neither has it. Always carries
    the source, the country and the row it came from."""
    for row in (*TRADES.get(str(trade or ""), ()), ALL):
        value = ROWS[row].get(metric)
        if value is not None:
            return {"value": value, "metric": metric, "row": row, "row_label": ROWS[row]["label"], "source": SOURCE,
                    "country": COUNTRY, "currency": CURRENCY if metric in ("cpc", "cpl") else "",
                    "recorded": RECORDED, "verify_by": VERIFY_BY, "stale": stale()}
    return {}
