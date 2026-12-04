"""The reviewer: a SECOND agent that took no part in producing an audit, a strategy or a report, and reads it
against docs/SEO-METHOD.md before a client may see it. Its question: would a senior SEO sign this?

Two parts, both must pass:
1. CHECKS in code - the failures the owner named, each one a function here and a test in tests/test_seo_review.py:
   a measurement that contradicts an earlier one; the client's own host listed as a competitor; a platform
   presented as a competitor; a phrase with no measured volume; duplicate variants; a recommendation the system
   cannot execute on this site; a figure without a source and an Israel-time timestamp.
2. THE SIGNATURE - one call on the top model, given the method document and a digest of the work, with its own
   prompt and no part of the producer's conversation.

A failed review BLOCKS release and alerts the owner with the reasons. A review that could not run is a failed
review: nothing reaches a client unreviewed. This module produces nothing and changes nothing in the work.
"""
import json
import os
from datetime import datetime, timezone

SERVICE_NAME = "seo_review"
REVIEWER = "seo_reviewer"
METHOD_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "SEO-METHOD.md")
COMPETITOR_LISTS = (("page_one", "actual"), ("page_one", "actual_not_named"), ("backlinks", "ranking_above"), ("backlinks", "compared_with"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(text) -> str:
    return " ".join(str(text or "").lower().split())


def _hosts(research: dict, audit: dict) -> dict:
    from core import seo_method
    hosts = (research or {}).get("hosts") or (audit or {}).get("hosts")
    return hosts or {"main": (audit or {}).get("domain") or (research or {}).get("domain") or "", "own": []}


def _competitors(research: dict, audit: dict):
    """(where, domain) for every place the work presents a domain AS A COMPETITOR."""
    for part, key in COMPETITOR_LISTS:
        for row in ((audit or {}).get(part) or {}).get(key) or []:
            if isinstance(row, dict) and row.get("domain"):
                yield f"audit.{part}.{key}", row["domain"]
    for name, arena in ((research or {}).get("arena") or {}).items():
        for row in (arena or {}).get("comparable") or []:
            if row.get("domain"):
                yield f"arena[{name}].comparable", row["domain"]


def own_host_as_competitor(research: dict, audit: dict) -> list:
    from core import seo_method
    hosts = _hosts(research, audit)
    return [f"the client's own host {domain} is listed as a competitor ({where})"
            for where, domain in _competitors(research, audit) if seo_method.is_own(domain, hosts)]


def platform_as_competitor(research: dict, audit: dict) -> list:
    from core import seo_audit, seo_method
    return [f"the platform {domain} is presented as a competitor ({where})"
            for where, domain in _competitors(research, audit)
            if not seo_audit.comparable(domain) or seo_method.result_kind(domain) != "site"]


def contradictions(research: dict, audit: dict) -> list:
    """The same thing measured twice must say the same: a phrase's position, a phrase's volume, a topic's group."""
    out, positions, volumes = [], {}, {}
    for row in (audit or {}).get("positions") or []:
        if row.get("state") == "ranking":
            positions[_norm(row.get("phrase"))] = row.get("position")
    for row in ((research or {}).get("demand") or {}).get("rows") or []:
        volumes[_norm(row["phrase"])] = row.get("volume")
    for row in ((audit or {}).get("phrases") or {}).get("rows") or [] if isinstance((audit or {}).get("phrases"), dict) else []:
        volume = (row.get("volume") or {}).get("value") if isinstance(row.get("volume"), dict) else row.get("volume")
        known = volumes.get(_norm(row.get("phrase")))
        if isinstance(volume, int) and isinstance(known, int) and volume != known:
            out.append(f"\"{row.get('phrase')}\": {volume} monthly searches in the audit, {known} in the research")
    for row in ((research or {}).get("strategy") or {}).get("map") or []:
        measured = positions.get(_norm(row.get("lead")))
        said = row.get("position")
        if isinstance(said, int) and isinstance(measured, int) and said != measured:
            out.append(f"\"{row.get('lead')}\": position {said} in the strategy, {measured} in the audit")
        if isinstance(said, int):
            group = "defend" if said <= 3 else "quick_wins" if said <= 20 else "new_territory"
            if row.get("group") != group:
                out.append(f"\"{row.get('topic')}\" is in {row.get('group')} with a measured position of {said}")
        elif row.get("group") in ("defend", "quick_wins"):
            out.append(f"\"{row.get('topic')}\" is in {row.get('group')} with no measured position")
    return out


def found_not_ranking(audit: dict) -> list:
    """A phrase taken into the audit BECAUSE the site already appears for it, and then stored as not in the results:
    the two reads contradict each other, and the audit may be reading the wrong host or the wrong results."""
    phrases = (audit or {}).get("phrases")
    origins = {_norm(p.get("phrase")): p.get("origin") for p in (phrases.get("rows") if isinstance(phrases, dict) else None) or []}
    return [f"\"{row.get('phrase')}\" entered the audit as a phrase the site already appears for, and the audit stored it as not found"
            for row in (audit or {}).get("positions") or []
            if row.get("state") == "not_ranking" and origins.get(_norm(row.get("phrase"))) == "found"]


def phrases_without_volume(research: dict) -> list:
    if not research:
        return []
    measured = {_norm(r["phrase"]) for r in (research.get("demand") or {}).get("rows") or [] if isinstance(r.get("volume"), int) and r["volume"] > 0}
    for row in (research.get("demand") or {}).get("rows") or []:
        measured.update(_norm(v) for v in row.get("variants") or [] if _norm(row["phrase"]) in measured)
    # a KNOWN phrase (agreed / found) Keyword Planner did not measure keeps its topic, marked "not measured": said, not hidden
    return [f"\"{phrase}\" is in topic \"{topic.get('topic')}\" with no measured volume"
            for topic in research.get("topics") or [] if not (topic.get("known") and topic.get("volume_state") == "not_measured")
            for phrase in topic.get("phrases") or [] if _norm(phrase) not in measured]


def known_phrase_missing(research: dict) -> list:
    """Every phrase the business already has (agreed, or found for the site) stands in a topic."""
    if not research:
        return []
    in_topics = {_norm(p) for t in research.get("topics") or [] for p in t.get("phrases") or []}
    for row in (research.get("demand") or {}).get("rows") or []:
        if _norm(row.get("phrase")) in in_topics:
            in_topics.update(_norm(v) for v in row.get("variants") or [])
    return [f"the known phrase \"{k.get('phrase')}\" ({k.get('origin')}) is in no topic"
            for k in research.get("known_phrases") or [] if _norm(k.get("phrase")) not in in_topics]


def stated_outranked(research: dict) -> list:
    """What the owner stated outranks what was inferred."""
    audiences = sorted((research or {}).get("audiences") or [], key=lambda a: a.get("rank") or 99)
    seen_inferred, out = False, []
    for a in audiences:
        if a.get("status") == "stated_by_owner" and seen_inferred:
            out.append(f"the audience \"{a.get('key')}\" was stated by the owner and is ranked {a.get('rank')}, below an inferred audience")
        seen_inferred = seen_inferred or a.get("status") == "hypothesis"
    return out


def held_audit_as_truth(research: dict) -> list:
    """With a held audit no topic is in defend / quick wins and no arena is measured."""
    if not ((research or {}).get("audit_state") or {}).get("held"):
        return []
    out = [f"\"{r.get('topic')}\" is in {r.get('group')} although the audit is held"
           for r in ((research or {}).get("strategy") or {}).get("map") or [] if r.get("group") in ("defend", "quick_wins")]
    return out + [f"the arena of \"{name}\" is read from a held audit" for name, a in ((research or {}).get("arena") or {}).items()
                  if (a or {}).get("state") == "measured"]


def duplicate_variants(research: dict) -> list:
    from core import seo_method
    seen, out = {}, []
    for row in ((research or {}).get("demand") or {}).get("rows") or []:
        key = (seo_method.variant_key(row.get("phrase")), row.get("volume"))
        if key[0] and key in seen:
            out.append(f"\"{row['phrase']}\" and \"{seen[key]}\" are close variants sharing {row.get('volume')} searches: one row")
        seen.setdefault(key, row.get("phrase"))
    return out


def cannot_execute(research: dict) -> list:
    """An action marked as the system's (alone or with approval) that the capability table says cannot be done here."""
    from core import seo_method
    caps, out = (research or {}).get("capabilities") or {}, []
    rows = list(((research or {}).get("strategy") or {}).get("plan_90_days") or []) + \
        [{"action": r["page"]["action"], "who_does": r.get("who_does"), "what": r.get("topic")} for r in ((research or {}).get("strategy") or {}).get("map") or [] if r.get("page")]
    for row in rows:
        if row.get("who_does") in ("system", "needs_approval") and seo_method.who_does(row.get("action"), caps) == "cannot":
            out.append(f"\"{row.get('what') or row.get('action')}\" is marked {row['who_does']} but the system cannot do {row.get('action')} on this site")
    return out


def unsourced_figures(node, path: str = "") -> list:
    """Every measured figure carries where it came from, when, and that moment in Israel time."""
    out = []
    if isinstance(node, dict):
        if node.get("state") == "measured" and ("value" in node or "volume" in node):
            missing = [k for k in ("source", "at") if not node.get(k)] + ([] if "at_israel" in node else ["at_israel"])
            if missing:
                out.append(f"a measured figure at {path or 'the top'} has no {', '.join(missing)}")
        for key, value in node.items():
            if key != "internal" or True:
                out += unsourced_figures(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for i, value in enumerate(node[:400]):
            out += unsourced_figures(value, f"{path}[{i}]")
    return out[:20]


def checks(research: dict = None, audit: dict = None) -> list:
    reasons = []
    for name, found in (("own_host", own_host_as_competitor(research, audit)), ("platform", platform_as_competitor(research, audit)),
                        ("contradiction", contradictions(research, audit)), ("found_not_ranking", found_not_ranking(audit)),
                        ("no_volume", phrases_without_volume(research)), ("known_missing", known_phrase_missing(research)),
                        ("stated_outranked", stated_outranked(research)), ("held_audit", held_audit_as_truth(research)),
                        ("duplicate_variant", duplicate_variants(research)), ("cannot_execute", cannot_execute(research)),
                        ("unsourced", unsourced_figures(research or {}, "research") + unsourced_figures(
                            {k: (audit or {}).get(k) for k in ("page_one", "above", "site_crawl", "technical", "backlinks")}, "audit"))):
        reasons += [{"check": name, "reason": text} for text in found]
    return reasons


SIGN_SYSTEM = """You are a senior SEO reviewer. You took NO part in producing the work below. You are given the agency's written
method and a digest of one piece of work (an audit, a strategy, or both) for one client. Decide: would a senior SEO
professional sign this and put it in front of the client?
Refuse to sign when: a stage of the method is missing or thin; a conclusion does not follow from the figures shown; an
audience has no real evidence; a topic's intent is misread; the page proposed for a topic is the wrong kind for what
Google shows there; priorities ignore volume, intent or difficulty; anything is promised (a ranking, a date); a link is
to be bought or exchanged; a figure is used that the digest marks not measured.
Do not refuse for style. Do not rewrite the work. Reasons: at most 6, each at most 25 words, each naming the exact item.
Return JSON only: {"sign": true | false, "reasons": [""]}"""


def _digest(kind: str, research: dict, audit: dict) -> dict:
    research, audit = research or {}, audit or {}
    strategy = research.get("strategy") or {}
    return {"kind": kind, "business": research.get("business"), "audiences": research.get("audiences"),
            "topics": [{k: t.get(k) for k in ("topic", "intent", "audience", "fit", "volume", "lead")} for t in research.get("topics") or []],
            "dropped": len((research.get("demand") or {}).get("dropped") or []),
            "arena": {name: {k: a.get(k) for k in ("state", "dominant", "result_kinds", "difficulty", "winning_page_type", "client_position")}
                      for name, a in (research.get("arena") or {}).items()},
            "map": [{k: r.get(k) for k in ("topic", "group", "position", "difficulty", "priority", "page", "who_does")} for r in strategy.get("map") or []],
            "plan_90_days": strategy.get("plan_90_days"), "cannibalisation": (research.get("inventory") or {}).get("cannibalisation"),
            "capabilities": {k: v.get("can") for k, v in ((research.get("capabilities") or {}).get("changes") or {}).items()},
            "audit": {"positions": [{k: r.get(k) for k in ("phrase", "state", "position")} for r in audit.get("positions") or []],
                      "page_one": (audit.get("page_one") or {}).get("actual"), "strategy": audit.get("strategy")} if audit else None}


def _sign_off(kind: str, client_id: int, research: dict, audit: dict) -> dict:
    """The signature call. The seam the tests replace."""
    from core import claude_json
    from core.model_routing import TIER_MODELS
    with open(METHOD_PATH, encoding="utf-8") as f:
        method = f.read()
    raw = claude_json.safe_claude_json_call(
        SIGN_SYSTEM, json.dumps({"method": method, "work": _digest(kind, research, audit)}, ensure_ascii=False, default=str),
        max_tokens=900, model=TIER_MODELS["heavy"], client_id=client_id, cost_category="claude_seo_report") or {}
    return {"sign": raw.get("sign") is True, "reasons": [str(r)[:220] for r in (raw.get("reasons") or [])[:6]]}


def _alert(text: str):
    try:
        from core.agent_base import agent_alert
        agent_alert(SERVICE_NAME, [text])
    except Exception as e:
        print(f"[{SERVICE_NAME}] alert not sent ({type(e).__name__}): {text[:300]}")


def review(kind: str, client_id: int, research: dict = None, audit: dict = None) -> dict:
    """{"passed", "reasons": [{"check", "reason"}], "reviewer", "at", "at_israel"}. Never raises: a review that could not
    run did not pass. A failure alerts the owner once, with the reasons."""
    from core import seo_audit
    at = _now()
    try:
        reasons = checks(research, audit)
    except Exception as e:
        reasons = [{"check": "review_failed", "reason": f"the checks could not run ({type(e).__name__})"}]
    if not reasons:                       # the signature is asked only for work that passed the checks (it costs)
        try:
            signed = _sign_off(kind, client_id, research, audit)
            if not signed.get("sign"):
                reasons += [{"check": "signature", "reason": r} for r in signed.get("reasons") or ["refused without a reason"]]
        except Exception as e:
            reasons.append({"check": "review_failed", "reason": f"the reviewer could not be asked ({type(e).__name__})"})
    out = {"passed": not reasons, "reasons": reasons, "reviewer": REVIEWER, "kind": kind, "at": at, "at_israel": seo_audit.israel_time(at)}
    if reasons:
        _alert(f"client {client_id}: the SEO {kind} did not pass review and is NOT released. "
               + "; ".join(r["reason"] for r in reasons[:8]))
    return out
