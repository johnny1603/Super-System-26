"""The client's ORGANIC REPORT in the approved design - the DATA of the page (2026-12-05).

Built NEXT TO the existing report (core/seo_audit.client_view + page_html), never instead of it: nothing here is read
by a client page until the owner says so. Today its one reader is the owner's preview
(GET /api/admin/organic-report/{client_id}, scripts/organic_report_preview.sh).

THIS MODULE HOLDS NO COPY. It turns what is STORED (the released audit, the signed research, the agreed goals) into
the page's data slots; the words of the page are the approved design's (docs/design/organic-report-design.html) and go
through the translation tables of the renderer. It makes no vendor call, no model call and no write.

THE RULES IT ENFORCES (the owner, 2026-12-05):
- A HELD audit shows nothing. Only a released audit (the reviewer signed) is read.
- A section or a row whose data was not measured is ABSENT (`hidden` says why, for the owner only).
- A position is shown only when at least two reads agreed on it (`decided`). A phrase that is unstable, suspect or
  was read once shows no position: its row says the position is measured in the next report (`next_report`). A place
  found by the single deeper read is `approximate` - a different kind, never a position.
- The client inside Google's AI overview, the images or the videos of a results page is a NOTE beside the row, never a
  position.
- Platforms and marketplaces are a separate short line, never competitors; the client's own hosts never appear among
  the sites above it.
- An audience is shown only when the owner stated it or the client confirmed it. A hypothesis is not shown.
- The forecast ("where this can reach") stays hidden until the owner approves a published click-through source.
- `strategy.internal` (the internal goals and the buffer) is never read here.
- A plan task the system cannot execute on this site is never shown as ours: it is left out of the client's stages and
  listed for the owner (`owner.cannot_execute`).
"""
import re
from datetime import date, datetime

SERVICE_NAME = "organic_report"
CTR_SETTING = "organic_report_ctr_source"      # admin setting: the published click-through source the owner approved
NEXT_REPORT, DECIDED, APPROXIMATE, NOT_FOUND = "next_report", "decided", "approximate", "not_found"
SHOWN_AUDIENCES = ("stated_by_owner", "confirmed")
# The elements of a results page in which the client can appear beside the organic results (vendor type -> our note)
NOTE_TYPES = {"ai_overview": "ai_overview", "images": "images", "video": "video", "short_videos": "video"}
PEAK_RATIO = 1.3              # a month is a peak when it holds this many times the year's monthly mean
SEASONAL_RATIO = 1.5          # the year is called seasonal only when its highest month holds this many times its median
SLOT = re.compile(r"\[[^\[\]\n]{1,80}\]")       # a data slot of the design left unfilled: may never reach a client
CLEAN_ISSUES = ("is_broken", "is_4xx_code", "is_5xx_code", "broken_links", "broken_resources")


def _src(source: str, at: str) -> dict:
    from core import seo_audit
    return {"source": source or "", "at": at or "", "at_israel": seo_audit.israel_time(at) if at else ""}


def _measured(item) -> bool:
    return isinstance(item, dict) and item.get("state") == "measured" and item.get("value") is not None


# ─── Positions ───────────────────────────────────────────────────────────────

def standing(row: dict) -> dict:
    """How ONE phrase's position may be shown. `decided` only by agreement of at least two reads."""
    from core import seo_audit
    row = row or {}
    state, agreeing = row.get("state"), int(((row.get("decided") or {}).get("agreeing")) or 0)
    notes = sorted({NOTE_TYPES[e.get("type")] for e in row.get("in_other_elements") or [] if e.get("type") in NOTE_TYPES})
    out = {"kind": NEXT_REPORT, **({"notes": notes} if notes and state not in (seo_audit.SUSPECT, seo_audit.UNSTABLE) else {})}
    if state == "ranking" and agreeing >= 2 and isinstance(row.get("position"), int):
        out.update(kind=DECIDED, position=row["position"])
    elif state == seo_audit.APPROXIMATE and isinstance((row.get("approximate") or {}).get("position"), int):
        out.update(kind=APPROXIMATE, position=row["approximate"]["position"], single_read=True)
    elif state == "not_ranking" and agreeing >= 2:
        out.update(kind=NOT_FOUND, depth=row.get("depth") or seo_audit.AGREE_DEPTH)
    if out["kind"] != NEXT_REPORT and row.get("at"):
        out.update(_src("search_results", row["at"]))
    return out


def _own(host: str, domain: str, hosts: dict) -> bool:
    from core import seo_audit, seo_method
    return seo_audit.same_site(host, domain) or (bool(hosts) and seo_method.is_own(host, hosts))


# ─── Part A ──────────────────────────────────────────────────────────────────

def _standing_rows(audit: dict, research: dict) -> list:
    from core import seo_audit
    positions = {seo_audit._norm(r.get("phrase")): r for r in audit.get("positions") or []}
    actions = {m["topic"]: m for m in ((research or {}).get("strategy") or {}).get("map") or []}
    rows = []
    if research:
        for topic in research.get("topics") or []:
            if topic.get("volume_state") == "not_measured" or not topic.get("volume"):
                continue                                     # a topic with no measured volume has no row
            read = next((positions[seo_audit._norm(p)] for p in [topic["lead"]] + list(topic["phrases"]) if seo_audit._norm(p) in positions), None)
            plan = actions.get(topic["topic"]) or {}
            row = {"topic": topic["topic"], "lead": topic["lead"], "variants": [p for p in topic["phrases"] if p != topic["lead"]],
                   "monthly_searches": int(topic["volume"]), "position": standing(read)}
            if plan.get("who_does") in ("system", "needs_approval") and (plan.get("page") or {}).get("action"):
                row["action"] = {"kind": plan["page"]["action"], "target_page": plan.get("target_page") or "", "who": plan["who_does"]}
            rows.append(row)
    else:
        for phrase in (audit.get("phrases") or {}).get("rows") or []:
            if _measured(phrase.get("volume")) and phrase["volume"]["value"] > 0:
                rows.append({"topic": phrase["phrase"], "lead": phrase["phrase"], "variants": [], "monthly_searches": int(phrase["volume"]["value"]),
                             "position": standing(positions.get(seo_audit._norm(phrase["phrase"])))})
    return sorted(rows, key=lambda r: -r["monthly_searches"])


def _above(audit: dict) -> dict:
    """Comparable sites standing above the client, with the links read for them. Platforms: a separate line."""
    from core import seo_audit
    domain, hosts = audit.get("domain") or "", audit.get("hosts") or {}
    links = audit.get("backlinks") or {}
    rows = []
    for r in links.get("ranking_above") or []:
        if not r.get("domain") or not seo_audit.comparable(r["domain"]) or _own(r["domain"], domain, hosts):
            continue
        row = {"domain": r["domain"], "phrases": r.get("phrases"), "of": r.get("of")}
        if _measured(r.get("links")):
            row["links"] = r["links"]["value"]
        if _measured(r.get("linking_sites")):
            row["linking_sites"] = r["linking_sites"]["value"]
        rows.append(row)
    platforms = [p["domain"] for p in (audit.get("page_one") or {}).get("platforms") or []
                 if p.get("domain") and not _own(p["domain"], domain, hosts)]
    if not rows and not platforms:
        return {}
    return {"rows": rows, "platforms": platforms, **_src("search_results", (audit.get("page_one") or {}).get("at") or links.get("at") or "")}


def _site(audit: dict) -> dict:
    tech, crawl, links = audit.get("technical") or {}, audit.get("site_crawl") or {}, audit.get("backlinks") or {}
    out, rows = {}, []
    scores = [p["onpage_score"] for p in tech.get("pages") or [] if p.get("state") == "measured" and isinstance(p.get("onpage_score"), (int, float))]
    if scores:
        # the vendor's on-page score is 0-100 a page; the page shows it out of 10 over the pages that were checked
        out["score"] = {"out_of_10": round(sum(scores) / len(scores) / 10, 1), "pages": len(scores),
                        **_src("page_crawl", next(p["at"] for p in tech["pages"] if p.get("state") == "measured"))}
    two = tech.get("two_hosts") or {}
    if two.get("issue"):
        # THE FIRST TECHNICAL ISSUE: the same site answers under two addresses
        out["two_hosts"] = {"main": audit.get("domain") or "", "other_hosts": [h["host"] for h in two.get("other_hosts") or []],
                            "outranks_main": bool(two.get("outranks_main")), **_src("search_results", two.get("at") or "")}
    summary = tech.get("summary") or {}
    crawled_at = next((p.get("at") for p in tech.get("pages") or [] if p.get("state") == "measured"), "")
    clean = [k for k in CLEAN_ISSUES if k in summary]
    if clean:
        bad = max(summary[k]["pages"] for k in clean)
        rows.append({"key": "clean_site", "ok": bad == 0, "pages": bad, "of": max(summary[k]["of"] for k in clean), **_src("page_crawl", crawled_at)})
    if "no_structured_data" in summary:
        s = summary["no_structured_data"]
        rows.append({"key": "structured_data", "ok": s["pages"] == 0, "pages": s["pages"], "of": s["of"], **_src("page_crawl", crawled_at)})
    if _measured(tech.get("sitemap")):
        rows.append({"key": "sitemap", "ok": bool(tech["sitemap"]["value"]), **_src("site_files", tech["sitemap"].get("at"))})
    if _measured(crawl.get("orphan_pages")):
        o = crawl["orphan_pages"]
        rows.append({"key": "internal_links", "ok": o["value"] == 0, "pages": o["value"], "of": o.get("of"), **_src("site_crawl", o.get("at"))})
    if _measured(tech.get("mobile_speed")):
        rows.append({"key": "mobile_speed", "score": tech["mobile_speed"]["value"], **_src("page_speed", tech["mobile_speed"].get("at"))})
    own = links.get("own") or {}
    if _measured(own.get("linking_sites")) and _measured(own.get("links")):
        rows.append({"key": "incoming_links", "linking_sites": own["linking_sites"]["value"], "links": own["links"]["value"],
                     **_src("links", own["links"].get("at"))})
    if rows:
        out["rows"] = rows
    return out


# ─── Part B ──────────────────────────────────────────────────────────────────

def _months(phrases: list, by_phrase: dict) -> list:
    """The monthly searches of several phrases added up, oldest first: [{"year", "month", "searches"}]. Only months
    every phrase that has monthly data reports."""
    total = {}
    for phrase in phrases:
        for m in (by_phrase.get(phrase) or {}).get("monthly") or []:
            if isinstance(m, dict) and isinstance(m.get("searches"), (int, float)) and m.get("year") and m.get("month"):
                key = (int(m["year"]), int(m["month"]))
                total[key] = total.get(key, 0) + int(m["searches"])
    return [{"year": y, "month": mo, "searches": n} for (y, mo), n in sorted(total.items())]


def peak_months(months: list) -> list:
    """The months that stand out in a full year of monthly values; nothing when the year is not whole or is flat."""
    year = months[-12:]
    if len(year) < 12:
        return []
    mean = sum(m["searches"] for m in year) / 12
    if mean <= 0:
        return []
    peaks = sorted((m for m in year if m["searches"] >= mean * PEAK_RATIO), key=lambda m: -m["searches"])[:3]
    return sorted(m["month"] for m in peaks)


def _audiences(research: dict) -> list:
    by_phrase = {r["phrase"]: r for r in (research.get("demand") or {}).get("rows") or []}
    cards = []
    for audience in research.get("audiences") or []:
        if audience.get("status") not in SHOWN_AUDIENCES:
            continue                                         # a hypothesis the client did not confirm is not shown
        topics = [t for t in research.get("topics") or [] if t.get("audience") == audience["key"]
                  and t.get("volume_state") != "not_measured" and t.get("volume")]
        if not topics:
            continue                                         # nothing measured for this audience: no card
        topics.sort(key=lambda t: -t["volume"])
        card = {"key": audience["key"], "who": audience.get("who") or "", "status": audience["status"],
                "monthly_searches": sum(int(t["volume"]) for t in topics), "leading_phrases": [t["lead"] for t in topics[:3]]}
        peaks = peak_months(_months([p for t in topics for p in t["phrases"]], by_phrase))
        if peaks:
            card["peak_months"] = peaks
        cards.append(card)
    return cards


def _market(research: dict) -> dict:
    demand = research.get("demand") or {}
    by_phrase = {r["phrase"]: r for r in demand.get("rows") or []}
    topics = [t for t in research.get("topics") or [] if t.get("volume_state") != "not_measured" and t.get("volume")]
    if not topics:
        return {}
    total = sum(int(t["volume"]) for t in topics)
    at = next((r.get("at") for r in demand.get("rows") or [] if r.get("at")), research.get("built_at") or "")
    out = {"total_monthly_searches": total,
           "bars": [{"topic": t["topic"], "monthly_searches": int(t["volume"]), "share": round(int(t["volume"]) / total, 4)}
                    for t in sorted(topics, key=lambda t: -t["volume"])],
           **_src("keyword_planner", at)}
    months = _months([p for t in topics for p in t["phrases"]], by_phrase)
    if len(months) >= 3:
        out["last_three_months"] = months[-3:]
    year = sorted(m["searches"] for m in months[-12:])
    if len(year) == 12 and year[6] > 0 and year[-1] >= SEASONAL_RATIO * ((year[5] + year[6]) / 2):
        out["seasonality"] = {"peak_months": peak_months(months)}           # said only when the year's data supports it
    lows = [by_phrase[t["lead"]]["low_bid"] for t in topics if isinstance((by_phrase.get(t["lead"]) or {}).get("low_bid"), (int, float))]
    highs = [by_phrase[t["lead"]]["high_bid"] for t in topics if isinstance((by_phrase.get(t["lead"]) or {}).get("high_bid"), (int, float))]
    if lows and highs:
        out["paid_click"] = {"low": min(lows), "high": max(highs), "currency": demand.get("currency") or ""}
    return out


def _prospects(audit: dict) -> dict:
    links = audit.get("backlinks") or {}
    domain, hosts = audit.get("domain") or "", audit.get("hosts") or {}
    if links.get("gap_state") != "measured":
        return {}
    rows = [{"domain": g["domain"], "links_to": list(g.get("links_to") or []), "rank": (g.get("quality") or {}).get("rank")}
            for g in links.get("gap") or [] if g.get("domain") and not _own(g["domain"], domain, hosts)]
    return {"rows": rows, **_src("links", links.get("at") or "")} if rows else {}


def _stages(research: dict) -> tuple:
    """(the plan steps the client sees, the steps the system cannot execute on this site - for the owner)."""
    shown, cannot = [], []
    for step in ((research.get("strategy") or {}).get("plan_90_days")) or []:
        item = {"order": step.get("order"), "section": step.get("section"), "weeks": step.get("weeks"), "action": step.get("action"),
                "topic": step.get("topic"), "target_page": step.get("target_page"), "what": step.get("what")}
        if step.get("who_does") in ("system", "needs_approval"):
            # everything the system writes on a client's site goes through the client's approval
            shown.append({**item, "who": "ours" if step["who_does"] == "system" else "needs_client_approval"})
        else:
            cannot.append({**item, "why": "no function of the system makes this change on this site"})
    return shown, cannot


def stop_rule(goals: dict) -> dict:
    """When we stop and change direction: three months from the day the goals were AGREED. No goals = the rule, no date."""
    at = str((goals or {}).get("agreed_at") or "")[:10]
    try:
        agreed = date.fromisoformat(at)
    except ValueError:
        return {"dated": False}
    month, year = agreed.month + 3, agreed.year
    if month > 12:
        month, year = month - 12, year + 1
    day = agreed.day
    while True:
        try:
            by = date(year, month, day)
            break
        except ValueError:
            day -= 1                                         # the 31st of a month that has 30
    return {"dated": True, "goals_agreed_on": agreed.isoformat(), "by": by.isoformat()}


# ─── The whole page ──────────────────────────────────────────────────────────

def _ctr_source():
    try:
        from core import admin_service
        value = admin_service.get_setting(CTR_SETTING)
    except Exception:
        value = None
    return value if isinstance(value, dict) and value.get("approved") and value.get("name") and value.get("published") else None


def _load(client_id: int) -> tuple:
    from core import seo_audit, seo_method, quarter_goals
    from agents import client_agent
    try:
        research = seo_method.stored(client_id) or {}
    except Exception:
        research = {}
    try:
        goals = quarter_goals.agreed(client_id)
    except Exception:
        goals = {}
    try:
        client = client_agent.get_client(client_id) or {}
    except Exception:
        client = {}
    return seo_audit.stored(client_id), research, goals, client


def view(client_id: int, audit_value: dict = None, research: dict = None, goals: dict = None, client: dict = None,
         ctr_source: dict = None, load: bool = True) -> dict:
    """The page's data for the OWNER's preview: the client's sections under `page`, and beside them `owner` (what is
    hidden and why, the tasks the system cannot execute). `client_page()` is what a client page may ever be given."""
    from core import seo_audit
    if load and audit_value is None:
        audit_value, research, goals, client = _load(client_id)
        ctr_source = _ctr_source()
    if not audit_value or not audit_value.get("latest"):
        return {"available": False, "reason": "no_audit"}
    if seo_audit.held_reason(audit_value):
        return {"available": False, "reason": "audit_held"}          # A HELD AUDIT SHOWS NOTHING
    audit = audit_value["latest"]
    hidden, page = {}, {}
    signed = bool(research) and bool((research.get("review") or {}).get("passed")) and research.get("status") == "ready"
    usable = research if signed else None
    if research and not signed:
        hidden["research"] = "the research is not signed by the reviewer: every section that stands on it is hidden"
    elif not research:
        hidden["research"] = "no research is stored for this client"
    page["header"] = {"client_name": str((client or {}).get("business_name") or (client or {}).get("name") or ""),
                      "domain": audit.get("domain") or "", **_src("", audit.get("built_at") or "")}

    rows = _standing_rows(audit, usable)
    if rows:
        page["standing"] = {"rows": rows}
    else:
        hidden["standing"] = "no topic or phrase with a measured volume"
    for key, built, why in (("above", _above(audit), "no comparable site was read above the client"),
                            ("site", _site(audit), "no page check, crawl, speed or link figure is measured"),
                            ("prospects", _prospects(audit), "the link comparison was not measured or found no site")):
        if built:
            page[key] = built
        else:
            hidden[key] = why
    if "site" in page and "score" not in page["site"]:
        hidden["site.score"] = "the on-page score is not stored in this audit (stored from 2026-12-05 on)"

    cannot = []
    if usable:
        for key, built, why in (("audiences", _audiences(usable), "no audience was stated by the owner or confirmed by the client (or none has a measured topic)"),
                                ("market", _market(usable), "no topic has a measured volume")):
            if built:
                page[key] = {"cards": built} if key == "audiences" else built
            else:
                hidden[key] = why
        steps, cannot = _stages(usable)
        if steps:
            page["stages"] = {"steps": steps}
        else:
            hidden["stages"] = "the 90-day plan holds no step the system can execute on this site"
    page["stop_rule"] = stop_rule(goals)
    if (audit.get("search_console") or {"state": "not_connected"}).get("state") == "not_connected":
        page["not_connected"] = ["search_console"]
    # THE FORECAST: hidden until the owner approves a published click-through source. Nothing is computed before that.
    if ctr_source:
        hidden["forecast"] = f"source approved ({ctr_source.get('name')}, {ctr_source.get('published')}): the computation is built with the page"
    else:
        hidden["forecast"] = "no click-through source is approved (admin setting organic_report_ctr_source)"
    headline = {}
    if rows:
        headline["monthly_searches"] = sum(r["monthly_searches"] for r in rows)
        headline["topics"] = len(rows)
        decided = [r for r in rows if r["position"]["kind"] == DECIDED]
        if decided:
            headline["in_first_ten"] = sum(1 for r in decided if r["position"]["position"] <= 10)
            best = min(decided, key=lambda r: r["position"]["position"])
            headline["best_position"] = {"topic": best["topic"], "position": best["position"]["position"]}
    own_links = next((r for r in (page.get("site") or {}).get("rows") or [] if r["key"] == "incoming_links"), None)
    if own_links:
        headline["linking_sites"] = own_links["linking_sites"]
    if headline:
        page["headline"] = headline
    # what Uri's opening sentences may stand on (the sentences themselves are written and reviewed with the page)
    strongest = min((r for r in rows if r["position"]["kind"] == DECIDED), key=lambda r: r["position"]["position"], default=None)
    gap = max((r for r in rows if r["position"]["kind"] in (NOT_FOUND, APPROXIMATE)), key=lambda r: r["monthly_searches"], default=None)
    facts = {**({"strongest": {"topic": strongest["topic"], "position": strongest["position"]["position"]}} if strongest else {}),
             **({"biggest_gap": {"topic": gap["topic"], "monthly_searches": gap["monthly_searches"]}} if gap else {})}
    hidden["opening"] = "Uri's opening sentences are not written yet (they are written from `owner.opening_facts` and pass the reviewer)"
    assert_no_slots(page)
    return {"available": True, "client_id": client_id, "built_at": audit.get("built_at"), "page": page,
            "owner": {"hidden": hidden, "cannot_execute": cannot, "opening_facts": facts,
                      "research": "signed" if signed else "not_signed" if research else "none"}}


def client_page(report: dict) -> dict:
    """What a client page may be given: the page only. Nothing of `owner`."""
    return {"available": True, "page": report["page"]} if (report or {}).get("available") else {"available": False}


def slots(node, path: str = "") -> list:
    """Every string in `node` that still holds a [data slot] of the design."""
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            found += slots(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, (list, tuple)):
        for i, value in enumerate(node):
            found += slots(value, f"{path}[{i}]")
    elif isinstance(node, str) and SLOT.search(node):
        found.append(path)
    return found


def assert_no_slots(node):
    """Square brackets never reach a client: a page that still holds one is not built."""
    found = slots(node)
    if found:
        raise ValueError(f"unfilled data slot in: {', '.join(found[:5])}")
