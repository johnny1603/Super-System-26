"""The DOMAIN layer: what we know about a TRADE in a PLACE (2026-11-28, docs/DOMAIN-LAYER.md).

  CRAFT     how social, paid search and SEO work            knowledge/*-craft.md
  DOMAIN    how carpentry works in Israel, in Haifa         THIS FILE's store
  BUSINESS  this specific carpenter                         core/brand_brief

The method is the QUESTIONS (fixed, `QUESTIONS`), the answers are per domain.
A domain file is shared by every client in that trade and place — which is
exactly why what may enter it is a matter of TRUST, enforced here in code:

THE POOLING WALL
  `admit()` is the ONLY function that writes a shared domain file, and it
  accepts a line under exactly one of three rules:
    public_research  the line rests on a URL the web search itself returned
    trade_general    general knowledge of the trade: always marked inferred,
                     never a money figure
    aggregate        figures from FIVE OR MORE distinct clients, counted here
  Anything bought with one client's money, data or account — their search
  terms, their conversion rates, their spend, their deals, their creative —
  has no rule that admits it. A word seen in one client's account enters only
  through `aggregate` (five clients) or through `public_research` (confirmed
  independently, in public). Performance never transfers at all.

  This module and core/domain_research (the one caller of `admit`) import
  NOTHING that can read a client's account, and
  tests/test_domain_pooling_wall.py fails when either gains such an import,
  when anything else calls `admit`, or when anything else touches the store.
  That test is the guarantee to every client that what they paid to learn is
  not handed to the business down the road. It is not a style rule.

Scope is trade x place, never the trade alone: country-level questions
(regulation, vocabulary, seasonality) are stored once per country and inherit
down; city-level questions (price) are stored per city and do not.

Every line carries: the question, a marking (observed | inferred), its source,
its date, the rule that admitted it, and it goes STALE after its question's
own expiry. `coverage()` says how thin the file is; a thin file is never
presented as a thick one.
"""
import hashlib
import re
from datetime import datetime, timezone

SERVICE_NAME = "domain_file"
PREFIX = "domain_file:"
MIN_CLIENTS = 5                          # below five, no aggregate at all
RULES = ("public_research", "trade_general", "aggregate")
MAX_TEXT = 300
MAX_LINES_PER_QUESTION = 4

# The inquiry structure, in the order an agent should read it. level: where the answer is stored
# (country inherits down to every city; city does not travel). expires_days: when a line goes stale.
# internal: may orient an agent, is never told to a client as a market fact (no declared basis yet).
# source "competitor_research": answered by the research that already exists per client, never here.
QUESTIONS = {
    "restrictions":    {"level": "country", "expires_days": 180,
                        "ask": "What may NOT be promised or advertised in this trade here (regulation, licensing, professional-ethics and platform advertising restrictions)?"},
    "trigger":         {"level": "country", "expires_days": 730,
                        "ask": "What happens in someone's life that creates the need (a renovation, a move, something broke)?"},
    "decision_cycle":  {"level": "country", "expires_days": 730,
                        "ask": "How long from need to purchase: minutes, days or months? Does it differ by kind of job?"},
    "who_decides":     {"level": "country", "expires_days": 730,
                        "ask": "Who decides and who else is in the room (one person, a couple, a business, a buyer who is not the user)?"},
    "repeat":          {"level": "country", "expires_days": 730,
                        "ask": "Is it bought once or again and again, and how often? Does keeping a customer matter here?"},
    "vocabulary":      {"level": "country", "expires_days": 730,
                        "ask": "What do CUSTOMERS call it, in their own language, versus what the trade calls it?"},
    "objections":      {"level": "country", "expires_days": 365,
                        "ask": "What stops the purchase (fit, time, trust, price, disruption)?"},
    "where_they_look": {"level": "country", "expires_days": 365,
                        "ask": "Where do people look for this: search, which social networks, groups, directories, word of mouth? By age if it differs."},
    "proof":           {"level": "country", "expires_days": 365,
                        "ask": "What proof persuades here (before and after, credentials, reviews, a guarantee)?"},
    "seasonality":     {"level": "country", "expires_days": 730,
                        "ask": "When does demand rise and fall through the year?"},
    "good_vs_bad_job": {"level": "country", "expires_days": 365,
                        "ask": "Which kind of job is usually worth having for a business in this trade and which is not? (A hypothesis: the owner's own answer lives in the brand brief.)"},
    "price_range":     {"level": "city", "expires_days": 180, "internal": True,
                        "ask": "What do people expect to pay, and what anchors that expectation? Only with a public source."},
    "competitors":     {"level": "city", "expires_days": 90, "source": "competitor_research",
                        "ask": "Who is strongest here, what do they promise, where do they advertise, where are they weak?"},
}
STORED = tuple(q for q, spec in QUESTIONS.items() if spec.get("source") != "competitor_research")

_SLUG = re.compile(r"^[a-z0-9_]{2,40}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_MONEY = re.compile(r"(?:₪|\$|€|£|\bnis\b|\bils\b|\busd\b|\beur\b|ש\"ח|שקל)", re.IGNORECASE)
_DIGIT = re.compile(r"\d")


class PoolingRefused(Exception):
    """A line no rule admits. `code` says which condition failed."""
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ─── Doors (patched in tests) ────────────────────────────────────────────────

_db_instance = None


def _db():
    global _db_instance
    if _db_instance is None:
        import os
        from supabase import create_client
        _db_instance = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    return _db_instance


def _read(key: str) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(key: str, value: dict):
    _db().table("app_settings").upsert({"key": key, "value": value, "updated_at": _now().isoformat()},
                                       on_conflict="key").execute()


def _keys() -> list:
    rows = _db().table("app_settings").select("key").like("key", f"{PREFIX}%").limit(2000).execute().data or []
    return [str(r["key"]) for r in rows]


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ─── Keys ────────────────────────────────────────────────────────────────────

def check_key(domain: str, country: str, city: str = ""):
    if not _SLUG.match(str(domain or "")):
        raise PoolingRefused("bad_domain")
    if not _COUNTRY.match(str(country or "")):
        raise PoolingRefused("bad_country")
    if city and not _SLUG.match(str(city)):
        raise PoolingRefused("bad_city")


def store_key(domain: str, country: str, city: str = "") -> str:
    check_key(domain, country, city)
    return f"{PREFIX}{domain}|{country}" + (f"|{city}" if city else "")


def domains() -> list:
    """Every trade slug that has a file, so a new client's key can reuse one."""
    try:
        return sorted({k[len(PREFIX):].split("|")[0] for k in _keys()})
    except Exception as e:
        print(f"[{SERVICE_NAME}] domain list unreadable ({type(e).__name__})")
        return []


# ─── The one writer ──────────────────────────────────────────────────────────

def _norm_url(url: str) -> str:
    out = re.sub(r"^https?://(www\.)?", "", str(url or "").strip().lower())
    return out.split("#")[0].split("?")[0].rstrip("/")


def was_returned(url: str, returned: list) -> bool:
    """Is this URL one the search itself returned? (same page, or a page under it)"""
    mine = _norm_url(url)
    if not mine or "." not in mine:
        return False
    return any(mine == other or mine.startswith(other + "/") or other.startswith(mine + "/")
               for other in (_norm_url(u) for u in returned or []) if other)


def _judge(entry: dict, has_city: bool, today: str) -> dict:
    """One entry → the stored line, or PoolingRefused. THE pooling rules."""
    question, rule = str(entry.get("question") or ""), str(entry.get("rule") or "")
    spec = QUESTIONS.get(question)
    if not spec or question not in STORED:
        raise PoolingRefused("unknown_question")
    if spec["level"] == "city" and not has_city:
        raise PoolingRefused("needs_city")
    text = " ".join(str(entry.get("text") or "").split())[:MAX_TEXT]
    if len(text) < 8:
        raise PoolingRefused("empty")
    evidence = entry.get("evidence") or {}
    if rule == "public_research":
        if set(evidence) - {"url", "returned"} or not was_returned(evidence.get("url"), evidence.get("returned")):
            raise PoolingRefused("source_not_returned_by_search")
        marking, source = "observed", str(evidence["url"]).strip()[:300]
    elif rule == "trade_general":
        if evidence:
            raise PoolingRefused("trade_general_takes_no_evidence")
        if spec.get("internal") or (_DIGIT.search(text) and _MONEY.search(text)):
            raise PoolingRefused("money_figure_without_source")
        marking, source = "inferred", "general knowledge of the trade"
    elif rule == "aggregate":
        try:
            clients = {int(c) for c in evidence.get("client_ids") or []}
        except (TypeError, ValueError):
            raise PoolingRefused("bad_client_ids")
        if set(evidence) - {"client_ids"} or len(clients) < MIN_CLIENTS:
            raise PoolingRefused("below_five_clients")
        marking, source = "observed", f"aggregate of {len(clients)} clients in this domain"    # never which clients
    else:
        raise PoolingRefused("no_rule_admits_this")
    return {"id": hashlib.sha1(f"{question}|{text}".encode("utf-8")).hexdigest()[:12], "q": question, "text": text,
            "marking": marking, "source": source, "rule": rule, "at": today}


def admit(domain: str, country: str, city: str, entries: list, research_pass: bool = False) -> dict:
    """THE ONLY WRITE to a shared domain file (see the module docstring: the
    pooling wall). Each entry: {"question", "text", "rule", "evidence"}.
    A line that no rule admits is refused and reported, never stored. Lines
    admitted for a question replace that question's earlier research lines;
    aggregate lines are replaced only by aggregate lines.
    Returns {"admitted": [...], "refused": [{"question", "code"}]}."""
    check_key(domain, country, city)
    today = _now().date().isoformat()
    admitted, refused = [], []
    for entry in entries or []:
        try:
            admitted.append(_judge(entry, bool(city), today))
        except PoolingRefused as e:
            refused.append({"question": str((entry or {}).get("question") or ""), "code": e.code})
    for level, key in (("country", store_key(domain, country)), ("city", store_key(domain, country, city) if city else "")):
        if not key:
            continue
        mine = [line for line in admitted if QUESTIONS[line["q"]]["level"] == level]
        if not mine and not research_pass:
            continue
        value = _read(key)
        lines = list(value.get("lines") or [])
        for question in {line["q"] for line in mine}:
            kinds = {("aggregate" if line["rule"] == "aggregate" else "research") for line in mine if line["q"] == question}
            lines = [old for old in lines if old.get("q") != question
                     or ("aggregate" if old.get("rule") == "aggregate" else "research") not in kinds]
            lines += [line for line in mine if line["q"] == question][:MAX_LINES_PER_QUESTION]
        value.update(lines=lines, domain=domain, country=country, city=city if level == "city" else "")
        if research_pass:
            value["researched_at"] = _now().isoformat()
        _write(key, value)
    return {"admitted": admitted, "refused": refused}


# ─── Reading ─────────────────────────────────────────────────────────────────

def _stale(line: dict, today) -> bool:
    try:
        age = (today - datetime.fromisoformat(str(line.get("at"))).date()).days
    except (TypeError, ValueError):
        return True
    return age > QUESTIONS.get(line.get("q"), {}).get("expires_days", 0)


def read(domain: str, country: str, city: str = "") -> dict:
    """Country lines (inherited) + this city's lines, each with level and stale."""
    today = _now().date()
    country_file = _read(store_key(domain, country))
    city_file = _read(store_key(domain, country, city)) if city else {}
    lines = []
    for level, value in (("country", country_file), ("city", city_file)):
        for line in value.get("lines") or []:
            if line.get("q") in STORED and QUESTIONS[line["q"]]["level"] == level:
                lines.append({**line, "level": level, "stale": _stale(line, today),
                              "internal": bool(QUESTIONS[line["q"]].get("internal"))})
    order = list(QUESTIONS)
    lines.sort(key=lambda line: order.index(line["q"]))
    return {"domain": domain, "country": country, "city": city, "lines": lines,
            "researched_at": {"country": str(country_file.get("researched_at") or ""),
                              "city": str(city_file.get("researched_at") or "") if city else ""}}


def research_age_days(domain: str, country: str, city: str = ""):
    """Days since the last research pass of the OLDEST level asked for; None = never."""
    got = read(domain, country, city)["researched_at"]
    ages = []
    for level in ("country", "city") if city else ("country",):
        try:
            when = datetime.fromisoformat(got[level].replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        ages.append((_now() - (when if when.tzinfo else when.replace(tzinfo=timezone.utc))).days)
    return max(ages)


def coverage(lines: list, has_city: bool) -> dict:
    """How thick the file really is. `level`: thin | partial | solid."""
    asked = [q for q in STORED if has_city or QUESTIONS[q]["level"] == "country"]
    live = [line for line in lines if not line["stale"]]
    answered = sorted({line["q"] for line in live}, key=list(QUESTIONS).index)
    sourced = sum(1 for line in live if line["marking"] == "observed")
    level = "thin" if len(answered) < 6 or sourced < 3 else "partial" if len(answered) < len(asked) - 1 or sourced < 8 else "solid"
    return {"level": level, "asked": len(asked), "answered": len(answered),
            "unanswered": [q for q in asked if q not in answered],
            "observed": sourced, "inferred": len(live) - sourced, "stale": len(lines) - len(live)}


def for_agents(domain: str, country: str, city: str = "", internal: bool = False) -> dict:
    """The file as an agent reads it. `internal=False` leaves out the
    internal-only questions (price): they never reach a client conversation."""
    got = read(domain, country, city)
    cover = coverage(got["lines"], bool(city))
    shown = [line for line in got["lines"] if internal or not line["internal"]]
    return {
        "trade": domain, "place": country + (f" / {city}" if city else " (country level only: no city on file)"),
        "how_much_we_know": (f"{cover['level'].upper()}: {cover['answered']} of {cover['asked']} questions answered, "
                             f"{cover['observed']} lines rest on a public source, {cover['inferred']} are inferred, "
                             f"{cover['stale']} are out of date."),
        "how_to_use": ("Shared knowledge of the trade, not facts about this business: the brand brief outranks it. "
                       "[observed] rests on a public page; [inferred] is a hypothesis to test, never a claim to make; "
                       "[stale] is past its date. Never present any of it to the client as measured market data."),
        "unanswered": cover["unanswered"],
        "lines": [f"{line['q']} [{line['marking']}{', stale' if line['stale'] else ''}, {line['at']}]"
                  f"{' [INTERNAL ORIENTATION ONLY, never told to the client]' if line['internal'] else ''}: {line['text']}"
                  for line in shown],
    }


def view(domain: str, country: str, city: str = "") -> dict:
    """For the admin page: every line with its source and the rule that admitted it."""
    got = read(domain, country, city)
    return {**got, "coverage": coverage(got["lines"], bool(city)),
            "questions": [{"q": q, "level": spec["level"], "expires_days": spec["expires_days"],
                           "internal": bool(spec.get("internal")), "elsewhere": spec.get("source", "")}
                          for q, spec in QUESTIONS.items()]}
