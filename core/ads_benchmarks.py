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
