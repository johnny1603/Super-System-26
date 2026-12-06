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
- The forecast ("where this can reach") is computed from the published click-through source the owner approved
  (CTR_SOURCE) and stays HIDDEN from the client until the owner turns it on for that client (client setting
  `organic_report_forecast`), after seeing the numbers in the preview.
- `strategy.internal` (the internal goals and the buffer) is never read here.
- A plan task the system cannot execute on this site is never shown as ours: it is left out of the client's stages and
  listed for the owner (`owner.cannot_execute`).
"""
import re
from datetime import date, datetime

SERVICE_NAME = "organic_report"
FORECAST_SETTING = "organic_report_forecast"   # client setting, default OFF: the owner turns the forecast on per client
# THE CLICK-THROUGH SOURCE (approved by the owner, 2026-12-05): SE Ranking, "CTR for Google's #1 organic result fell 44%
# in 2026" - the MEDIAN click-through rate by organic position, May to August 2026. The sample is NOT Israeli.
# The three scenarios (the owner's): conservative = position 3, likely = position 2, optimistic = position 1.
CTR_SOURCE = {"name": "SE Ranking", "title": "CTR for Google's #1 organic result fell 44% in 2026",
              "period": "2026-05/2026-08",
              "measure": "median", "israeli_sample": False, "by_position": {1: 0.090, 2: 0.040, 3: 0.030}}
SCENARIOS = (("conservative", 3), ("likely", 2), ("optimistic", 1))
FIRST_PAGE = 10
STAGE_ITEMS = 6               # plan steps listed in one stage of the page
NEXT_REPORT, DECIDED, APPROXIMATE, NOT_FOUND = "next_report", "decided", "approximate", "not_found"
SHOWN_AUDIENCES = ("stated_by_owner", "confirmed")
# THE PROPOSAL IS BUILT ON WHO THE BUYER IS (the owner, 2026-12-07): per audience, the measured phrases by the kind of
# search the research asked for that audience - the occasion, who it is bought for, the way it is asked for, the need.
# `product` (the literal noun) is not a kind here: those are the leading phrases.
BUYER_KINDS = ("occasion", "recipient", "intent", "need")
KIND_PHRASES = 4              # measured phrases shown per kind, by volume
# The designed page INSTEAD of the old one, and the forecast in it: for these clients only (admin settings, a list of
# ids; default the owner's own test account), until the owner has reviewed it live.
DESIGN_CLIENTS_SETTING = "organic_report_design_client_ids"
FORECAST_CLIENTS_SETTING = "organic_report_forecast_client_ids"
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
    checked = [p for p in tech.get("pages") or [] if p.get("state") == "measured"]
    home = next((p for p in checked if isinstance(p.get("onpage_score"), (int, float))), None)      # the home page is checked first
    if home:
        # THE SCORE: the data source's own on-page score of the HOME PAGE (0-100), shown out of 10 with stars of 5
        ten = round(float(home["onpage_score"]) / 10, 1)
        out["score"] = {"out_of_10": ten, "of_100": round(float(home["onpage_score"]), 2), "stars": max(0, min(5, int(ten / 2 + 0.5))),
                        "page": home.get("url") or "", **_src("page_crawl", home.get("at") or "")}
    if checked:
        out["pages_checked"] = len(checked)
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
        row = {"key": "sitemap", "ok": bool(tech["sitemap"]["value"]), "present": bool(tech["sitemap"]["value"]),
               **_src("site_files", tech["sitemap"].get("at"))}
        if row["present"] and "not_in_sitemap" in summary:
            # pages we checked that the site's own map does not list
            row.update(pages=summary["not_in_sitemap"]["pages"], of=summary["not_in_sitemap"]["of"], ok=summary["not_in_sitemap"]["pages"] == 0)
        rows.append(row)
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


def _buyer_kinds(audience_key: str, research: dict) -> dict:
    """{kind: [{"phrase", "monthly_searches"}]} - the seeds the research wrote FOR THIS AUDIENCE that Google measured,
    by the kind of search. A seed with no measured volume is not a row."""
    seeds = ((research.get("demand_seeds") or {}).get(audience_key) or {}).get("seed_kinds") or {}
    by_any = {}
    for row in (research.get("demand") or {}).get("rows") or []:
        for phrase in [row.get("phrase")] + list(row.get("variants") or []):
            by_any.setdefault(phrase, row)
    out, used = {}, set()
    for seed, kind in seeds.items():
        row = by_any.get(seed)
        if kind not in BUYER_KINDS or not row or not isinstance(row.get("volume"), int) or row["volume"] <= 0 or row["phrase"] in used:
            continue
        used.add(row["phrase"])
        out.setdefault(kind, []).append({"phrase": row["phrase"], "monthly_searches": row["volume"]})
    return {kind: sorted(out[kind], key=lambda r: -r["monthly_searches"])[:KIND_PHRASES] for kind in BUYER_KINDS if out.get(kind)}


def _audiences(research: dict) -> list:
    by_phrase = {r["phrase"]: r for r in (research.get("demand") or {}).get("rows") or []}
    cards = []
    for audience in research.get("audiences") or []:
        if audience.get("status") not in SHOWN_AUDIENCES:
            continue                                         # a hypothesis the client did not confirm is not shown
        topics = [t for t in research.get("topics") or [] if t.get("audience") == audience["key"]
                  and t.get("volume_state") != "not_measured" and t.get("volume")]
        kinds = _buyer_kinds(audience["key"], research)
        if not topics and not kinds:
            continue                                         # nothing measured for this audience: no card
        topics.sort(key=lambda t: -t["volume"])
        in_topics = {p for t in topics for p in t["phrases"]}
        beside = sum(r["monthly_searches"] for rows in kinds.values() for r in rows if r["phrase"] not in in_topics)
        card = {"key": audience["key"], "who": audience.get("who") or "", "status": audience["status"],
                "monthly_searches": sum(int(t["volume"]) for t in topics) + beside, "leading_phrases": [t["lead"] for t in topics[:3]]}
        for key in ("why", "buys_for"):
            if audience.get(key):
                card[key] = audience[key]
        if kinds:
            card["kinds"] = kinds
        peaks = peak_months(_months(sorted(in_topics | {r["phrase"] for rows in kinds.values() for r in rows}), by_phrase))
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


def forecast(rows: list) -> dict:
    """WHERE THIS CAN REACH: monthly visits from Google = the MEASURED monthly searches x the published click-through
    rate at an organic position (CTR_SOURCE), in the owner's three scenarios (position 3 / 2 / 1).
    The three horizons differ ONLY in which topics are counted - an assumption of ours, said in `assumption`:
      six months  = the topics where the client already stands in the first page (a decided position),
      a year      = the topics where the client was found at all (decided or approximate),
      two years   = every topic with a measured volume.
    A horizon with no topic is left out. An estimate: never a commitment and never the agreed goal."""
    def searches(kinds, limit=None):
        mine = [r for r in rows if r["position"]["kind"] in kinds and (limit is None or r["position"].get("position", 999) <= limit)]
        return len(mine), sum(r["monthly_searches"] for r in mine)
    horizons = []
    for key, (count, total) in (("six_months", searches((DECIDED,), FIRST_PAGE)), ("year", searches((DECIDED, APPROXIMATE))),
                                ("two_years", (len(rows), sum(r["monthly_searches"] for r in rows)))):
        if count:
            horizons.append({"horizon": key, "topics": count, "monthly_searches": total,
                             **{name: int(round(total * CTR_SOURCE["by_position"][pos])) for name, pos in SCENARIOS}})
    if not horizons:
        return {}
    return {"horizons": horizons, "source": {k: CTR_SOURCE[k] for k in ("name", "title", "period", "measure", "israeli_sample")},
            "scenarios": {name: {"position": pos, "ctr": CTR_SOURCE["by_position"][pos]} for name, pos in SCENARIOS},
            "assumption": "six months counts the topics already on the first page, a year the topics where the site was found at all, "
                          "two years every measured topic; each at position 3 (conservative) to position 1 (optimistic)"}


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

def _listed(setting: str, client_id: int) -> bool:
    """This client's id stands in an admin setting that is a list of ids. Any doubt = no."""
    try:
        from core import admin_service
        return str(int(client_id)) in re.findall(r"\d+", str(admin_service.get_setting(setting) or ""))
    except Exception:
        return False


def design_open_for(client_id: int) -> bool:
    """The designed page serves THIS client instead of the old one: the owner switched it on for everyone, or the
    client is in the owner's list (default: the owner's own test account). Any doubt = the old page."""
    try:
        from core import admin_service
        if admin_service.get_setting("organic_report_design_enabled") is True:
            return True
    except Exception:
        return False
    return _listed(DESIGN_CLIENTS_SETTING, client_id)


def _forecast_on(client_id: int) -> bool:
    """The owner turned the forecast on for THIS client (the client's own setting, or the owner's list). Any doubt = off."""
    try:
        from core import client_settings
        if client_settings.get(client_id).get(FORECAST_SETTING) is True:
            return True
    except Exception:
        return False
    return _listed(FORECAST_CLIENTS_SETTING, client_id)


def _search_console_offered() -> bool:
    """Connecting Google's own data about the site is something we can offer today (the round-2 flag). Off = the page
    never tells the client it takes one click."""
    try:
        from core import round2_flags
        return bool(round2_flags.search_console_enabled())
    except Exception:
        return False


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
         show_forecast: bool = None, load: bool = True, connect_offered: bool = None, include_held: bool = False) -> dict:
    """The page's data for the OWNER's preview: the client's sections under `page`, and beside them `owner` (what is
    hidden and why, the tasks the system cannot execute). `client_page()` is what a client page may ever be given."""
    from core import seo_audit
    if load and audit_value is None:
        audit_value, research, goals, client = _load(client_id)
    if show_forecast is None:
        show_forecast = _forecast_on(client_id) if load else False
    if connect_offered is None:
        connect_offered = _search_console_offered() if load else False
    if not audit_value or not audit_value.get("latest"):
        return {"available": False, "reason": "no_audit"}
    held = seo_audit.held_reason(audit_value)
    if held and not include_held:
        return {"available": False, "reason": "audit_held"}          # A HELD AUDIT SHOWS NOTHING
    # include_held is the OWNER'S preview only (the admin routes): no client route passes it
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
    if usable and not ((usable.get("business") or {}).get("characterization_lines_read")):
        hidden["characterization"] = ("the stored research did not read the characterization (it was built before 2026-12-07, or "
                                      "none was on file): the proposal half does not stand on who the buyer is until the research runs again")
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
        page["not_connected"] = {"what": ["search_console"], "connect_offered": bool(connect_offered)}
    # THE FORECAST: always computed for the owner; in the client's page only when the owner turned it on for this client
    estimate = forecast(rows)
    if estimate and show_forecast:
        page["forecast"] = estimate
    elif estimate:
        hidden["forecast"] = "computed (see owner.forecast); shown to the client only when the client setting organic_report_forecast is on"
    else:
        hidden["forecast"] = "no topic with a measured volume to compute from"
    # THE FOUR HEADLINE NUMBERS, in the design's order. Each stands on a measurement or is absent.
    decided = [r for r in rows if r["position"]["kind"] == DECIDED]
    best = min(decided, key=lambda r: r["position"]["position"], default=None)
    on_first_page = [r for r in decided if r["position"]["position"] <= FIRST_PAGE]
    own_links = next((r for r in (page.get("site") or {}).get("rows") or [] if r["key"] == "incoming_links"), None)
    headline = []
    if best:
        headline.append({"key": "best_position", "value": best["position"]["position"], "topic": best["lead"]})
    if decided:
        headline.append({"key": "first_page", "value": len(on_first_page)})
    if (page.get("site") or {}).get("score"):
        headline.append({"key": "site_score", "value": page["site"]["score"]["out_of_10"]})
    if own_links:
        headline.append({"key": "linking_sites", "value": own_links["linking_sites"]})
    if headline:
        page["headline"] = headline
    # URI'S OPENING stands on these and on nothing else: the strongest decided position, how many more topics are on
    # the first page, and the biggest topic the site is not on the first page for.
    gap = max((r for r in rows if r["position"]["kind"] in (NOT_FOUND, APPROXIMATE)
               or (r["position"]["kind"] == DECIDED and r["position"]["position"] > FIRST_PAGE)), key=lambda r: r["monthly_searches"], default=None)
    opening = {**({"strongest": {"topic": best["lead"], "position": best["position"]["position"]},
                   "more_on_first_page": max(0, len(on_first_page) - (1 if best["position"]["position"] <= FIRST_PAGE else 0))} if best else {}),
               **({"biggest_gap": {"topic": gap["lead"], "monthly_searches": gap["monthly_searches"]}} if gap else {})}
    page["opening"] = opening
    assert_no_slots(page)
    return {"available": True, "client_id": client_id, "built_at": audit.get("built_at"), "page": page,
            "owner": {"hidden": hidden, "cannot_execute": cannot, "forecast": estimate,
                      "forecast_shown_to_client": bool(estimate and show_forecast),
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


# ─── The variant for a client WITHOUT a site (states A and D, core/seo_newsite) ──────────────────────────────────────
# THE ORGANIC PROPOSAL. Data layer only: the designed page does not draw it yet (docs/SEO-METHOD.md lists what the
# page needs). Same honesty rules. It holds NO position of the client and NO forecast, and it exists for a client only
# when the reviewer signed the track.
PROPOSAL_SECTIONS = ("field", "audiences", "players", "site", "strategy", "aims", "tracks")
WINNABLE_ENTRY = 2            # an opening: a topic whose measured entry difficulty is 1-2


def _proposal_players(track: dict) -> dict:
    arenas = {n: a for n, a in (track.get("arena") or {}).items() if (a or {}).get("state") == "measured"}
    holders = [{"topic": name, "holders": [{"domain": c["domain"], "place": c["position"]} for c in arena.get("comparable") or []],
                "platforms": sorted({p["kind"] for p in arena.get("platforms") or []}), **_src("search_results", arena.get("at") or "")}
               for name, arena in arenas.items()]
    gaps = track.get("gaps") or {}
    out = {}
    if holders:
        out["holders"] = holders
    if track.get("competitors"):
        out["competitors"] = [{"domain": c["domain"], "topics": c["appears_in"]} for c in track["competitors"]]
    if gaps.get("state") == "measured":
        out["gaps"] = {"rows": [{"topic": g["topic"], "monthly_searches": g["volume"]} for g in gaps.get("gaps") or []],
                       "read_from": gaps.get("competitors_read") or [], "limit": gaps.get("limit") or "", **_src("site_crawl", gaps.get("at") or "")}
    return out


def _proposal_presence(track: dict) -> dict:
    seen = track.get("presence") or {}
    brand, out = seen.get("brand_read") or {}, {}
    social = sorted(set((seen.get("social") or {}).get("connected") or []))
    if social or (seen.get("social") or {}).get("named"):
        out["social"] = {"connected": social, "named": len((seen.get("social") or {}).get("named") or [])}
    if brand.get("state") == "measured":
        out["brand_name"] = {"listings": [{"domain": l["domain"], "kind": l["kind"]} for l in brand.get("listings") or [] if l.get("carries_the_name")],
                             "profile_block_seen": bool((brand.get("profile_block") or {}).get("seen")), **_src("search_results", brand.get("at") or "")}
    return out


def _proposal_site(track: dict) -> dict:
    """The page map through the four stages: the ground (what every site needs and what we need from the client), the
    launch set, months 2 to 3, later."""
    plan = track.get("plan") or {}
    pages = plan.get("pages") or []
    if not pages:
        return {}
    def rows(wave):
        return [{"topic": p["topic"], "type": p["type"], "title": p["title"], "monthly_searches": p["volume"],
                 **({"long_term": True} if p.get("long_term") else {})} for p in pages if p.get("wave") == wave]
    needs = sorted({n for p in pages if p.get("wave") == "launch" for n in p.get("needs_from_client") or []}
                   | {n for s in plan.get("structure") or [] for n in s.get("needs_from_client") or []})
    stages = [{"stage": 1, "pages": [{"page": s["page"]} for s in plan.get("structure") or []], "needs_from_client": needs},
              {"stage": 2, "wave": "launch", "pages": rows("launch")},
              {"stage": 3, "wave": "months_2_3", "pages": rows("months_2_3")},
              {"stage": 4, "wave": "later", "pages": rows("later")}]
    service = plan.get("site_service") or {}
    return {"stages": [s for s in stages if s["pages"]], "one_topic_one_page": True,
            **({} if service.get("covered") else {"requires_site_service": True})}


def proposal_view(client_id: int, track: dict = None, client: dict = None, load: bool = True, include_unsigned: bool = False) -> dict:
    """The proposal a client with no site receives, as data: `page` (the client's sections, in PROPOSAL_SECTIONS order,
    under part A "the market today" and part B "the proposal") and `owner` (what is hidden and why).
    `include_unsigned` is the OWNER's view only (the dry run, a track the reviewer held): no client route passes it."""
    from core import seo_newsite
    if load and track is None:
        try:
            track = seo_newsite.stored(client_id)
        except Exception:
            track = {}
        try:
            from agents import client_agent
            client = client_agent.get_client(client_id) or {}
        except Exception:
            client = {}
    track = track or {}
    state = (track.get("state") or {}).get("state")
    if state not in seo_newsite.TRACK_STATES or "plan" not in track:
        return {"available": False, "reason": "no_track"}
    signed = bool((track.get("review") or {}).get("passed")) and track.get("status") == "ready"
    if not include_unsigned and (track.get("dry_run") or not signed):
        return {"available": False, "reason": "dry_run" if track.get("dry_run") else "not_signed"}      # released only after the reviewer signs
    page, hidden = {}, {}
    page["header"] = {"client_name": str((client or {}).get("business_name") or track.get("business_name") or ""), "variant": "no_site",
                      "state": state, **_src("", track.get("built_at") or "")}
    lines = [{"question": l["question"], "text": l["text"], "basis": l["basis"]} for l in (track.get("field_picture") or {}).get("lines") or []
             if l.get("evidence")]
    market = _market(track)
    players, presence, site = _proposal_players(track), _proposal_presence(track), _proposal_site(track)
    strategy, goals = track.get("strategy") or {}, track.get("goals") or {}
    built = (("field", {"lines": lines} if lines else {}, "no line of the field picture has evidence"),
             ("audiences", {"cards": _audiences(track)} if _audiences(track) else {},
              "no audience was stated by the owner or confirmed by the client (or none has a measured topic)"),
             ("market", market, "no topic has a measured volume"),
             ("players", players, "no results page was read and no competitor crawl finished"),
             ("presence", presence, "no social profile is known and the brand-name read did not happen"),
             ("site", site, "no page is planned: no topic has a measured volume"),
             ("strategy", {"first_three_months": [{k: s[k] for k in ("order", "what") if k in s} for s in strategy.get("first_three_months") or []],
                           "not_in_the_package": [{"what": o["what"]} for o in strategy.get("out_of_package") or []],
                           "needs_from_client": sorted({n for s in strategy.get("first_three_months") or [] for n in s.get("needs") or []})}
              if strategy.get("first_three_months") or strategy.get("out_of_package") else {}, "the package could not be read or nothing is planned"),
             ("aims", {"goals_3_months": [{"kind": g["kind"], "what": g["what"]} for g in goals.get("goals_3_months") or []],
                       "beyond": [{"topic": d["topic"], "is_goal": False} for d in goals.get("directions_beyond") or []]}
              if goals.get("goals_3_months") else {}, "no goal can be proposed yet"),
             ("tracks", {"rows": [{"key": t["key"], "pages": t["opens"]["pages"], "topics": t["opens"]["topics"]} for t in strategy.get("tracks") or []]}
              if strategy.get("tracks") and site else {}, "no page map to describe the tracks from"))
    for key, value, why in built:
        if value:
            page[key] = value
        else:
            hidden[key] = why
    page["part_a"] = [k for k in ("market", "players", "presence") if k in page]             # the market today
    page["part_b"] = [k for k in PROPOSAL_SECTIONS if k in page]                              # the proposal
    page["stop_rule"] = stop_rule(None)
    hidden["standing"] = "a client with no site has no position: no position row is ever drawn in this variant"
    hidden["forecast"] = "never shown in this variant until a first audit exists"
    entry = seo_newsite.entries(track.get("arena"))
    measured_topics = [t for t in track.get("topics") or [] if t.get("volume_state") != "not_measured" and t.get("volume")]
    headline = []
    if market:
        headline.append({"key": "monthly_searches", "value": market["total_monthly_searches"]})
        headline.append({"key": "topics", "value": len(measured_topics)})
    if any((a or {}).get("state") == "measured" for a in (track.get("arena") or {}).values()):
        headline.append({"key": "comparable_competitors", "value": len({s for a in track["arena"].values() for s in (a or {}).get("sites") or []})})
        headline.append({"key": "winnable_openings", "value": sum(1 for v in entry.values() if v <= WINNABLE_ENTRY)})
    if headline:
        page["headline"] = headline
    return {"available": True, "variant": "no_site", "signed": signed, "page": page,
            "owner": {"hidden": hidden, "review": track.get("review"), "dry_run": bool(track.get("dry_run")),
                      "site_service": (track.get("plan") or {}).get("site_service")}}
