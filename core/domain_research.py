"""Day-one research of a trade in a place: ONE web-search pass (docs/DOMAIN-LAYER.md).

The only caller of `domain_file.admit`, and on the same side of the POOLING
WALL as it: this module is given a trade and a place and NOTHING about any
client. `cost_client_id` only says whose cost row the search lands on; it never
enters the prompt. It imports nothing that can read a client's account
(tests/test_domain_pooling_wall.py).

Shallow and fast on purpose: one pass answers the inquiry structure; a fresh
file (`REFRESH_DAYS`) for the same trade and place costs the next client
nothing. Deep research by need is a later slice.

What the model writes is not trusted to label itself: a line is `observed`
only when its URL is one the search actually returned (checked in `admit`);
otherwise it is stored as `inferred` general knowledge — or dropped when it
carries a money figure.
"""
from core import domain_file

SERVICE_NAME = "domain_research"
REFRESH_DAYS = 90
MAX_TOKENS = 2600

SYSTEM = """You research how ONE trade works in ONE place, for a marketing team that is about to work in it.
You are given only the trade and the place. Answer the numbered questions.

Run at most 3 focused searches in the language customers there use, then answer.

OUTPUT: plain lines only, nothing else, at most 3 lines per question, exactly:
<question_key> | <url or -> | <answer>

Rules, all absolute:
- <url> is a page your search returned that the answer rests on. Use "-" when the answer is your own
  general knowledge of the trade. Never write a URL you did not get from the search.
- <answer> is one sentence in English, at most 220 characters. For the vocabulary question, quote the
  customers' own words in their language inside the English sentence.
- NEVER invent a number. No market sizes, search volumes, conversion rates or prices from memory.
  A price belongs only on the price question and only with a URL; without one, write no price line.
- Answer about the trade in general. Never name or describe a specific business.
- When you know nothing reliable for a question, write no line for it. A missing line is correct;
  a guess dressed as a fact is not.
"""


def _user_message(label: str, country: str, city_label: str) -> str:
    asked = [f"{q}: {spec['ask']}" for q, spec in domain_file.QUESTIONS.items()
             if q in domain_file.STORED and (city_label or spec["level"] == "country")]
    place = f"{city_label}, {country}" if city_label else f"{country} (the country as a whole)"
    return f"TRADE: {label}\nPLACE: {place}\n\nQUESTIONS (key: question)\n" + "\n".join(asked)


def parse(text: str, returned: list) -> list:
    """The model's lines → entries for `admit`. A URL the search really
    returned → public_research. Any other line is what the model knows of the
    trade → trade_general (stored as inferred; admit refuses it when it
    carries a money figure). The model never labels its own confidence."""
    entries, seen = [], set()
    for raw in str(text or "").splitlines():
        parts = [p.strip() for p in raw.strip().lstrip("-*• ").split("|", 2)]
        if len(parts) != 3 or parts[0] not in domain_file.STORED or not parts[2]:
            continue
        question, url, answer = parts
        if (question, answer) in seen:
            continue
        seen.add((question, answer))
        if domain_file.was_returned(url, returned):
            entries.append({"question": question, "text": answer, "rule": "public_research",
                            "evidence": {"url": url, "returned": list(returned or [])}})
        else:
            entries.append({"question": question, "text": answer, "rule": "trade_general", "evidence": {}})
    return entries

def _search(system: str, message: str, cost_client_id):
    from core.claude_json import claude_web_search_call
    return claude_web_search_call(system, message, max_tokens=MAX_TOKENS, client_id=cost_client_id,
                                  cost_category="claude_domain_research", with_sources=True)


def day_one(domain: str, label: str, country: str, city: str = "", city_label: str = "",
            cost_client_id=None, force: bool = False) -> dict:
    """Answer the inquiry structure for this trade and place, once. A file
    researched within REFRESH_DAYS is left alone (zero searches). Never raises:
    {"researched": bool, "reason" | "admitted", "observed", "refused"}."""
    try:
        domain_file.check_key(domain, country, city)
        age = domain_file.research_age_days(domain, country, city)
        if age is not None and age <= REFRESH_DAYS and not force:
            return {"researched": False, "reason": "fresh", "age_days": age}
        trade = " ".join(str(label or domain).split())[:60]
        text, returned = _search(SYSTEM, _user_message(trade, country, " ".join(str(city_label or city).split())[:40]),
                                 cost_client_id)
        entries = parse(text, returned)
        out = domain_file.admit(domain, country, city, entries, research_pass=True)
        observed = sum(1 for line in out["admitted"] if line["marking"] == "observed")
        print(f"[{SERVICE_NAME}] {domain}|{country}|{city or '-'}: {len(out['admitted'])} admitted "
              f"({observed} observed), {len(out['refused'])} refused")
        return {"researched": True, "admitted": len(out["admitted"]), "observed": observed, "refused": out["refused"]}
    except Exception as e:
        print(f"[{SERVICE_NAME}] {domain}|{country}|{city or '-'}: research failed ({type(e).__name__})")
        return {"researched": False, "reason": "failed", "error": type(e).__name__}