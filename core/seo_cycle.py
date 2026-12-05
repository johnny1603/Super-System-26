"""THE THREE-MONTH CYCLE of the organic work, for every client, with or without a site (docs/SEO-METHOD.md,
"The three-month cycle"). Goals already run for three months from the day they are agreed (core/quarter_goals); this
module builds the cycle around that:

    open_period()   at the start: the baseline (the first audit, or for a client with no site the market picture and
                    the build plan), the agreed goals of the period, and the DIRECTIONS watched beyond it - a direction
                    is never a goal.
    (during)        the regular audits (the existing monthly re-run).
    run_due()       at the end, automatically: the research runs again, and then `review_now` compares the end with
                    the start and stores the review "what changed in three months".

The review says: what moved in the client's positions and in the site; what changed in the field (new players, players
that dropped, demand that rose or fell, new kinds of result); what was done from the plan and what was not, and why;
EVERY agreed goal as met or missed WITH ITS MEASURED NUMBER; the client's state (A/B/C/D) checked again; and proposed
goals for the next period.

RULES
- A missed goal is stated plainly with its number. No softening. The refund rule is the company's, not Uri's: the
  review reports the result and the account manager speaks about what follows.
- A goal nobody could measure is "not measured" - never met, never missed by silence.
- The review is released to the client only after the reviewer signs (core/seo_review.review_period), and the
  announcement ("take me") is NOT sent by this module: releasing is the owner's step until he wires it.
- Stored rows only + the method's own run. NO PAID READ IS BOUGHT HERE: the positions come from the stored audit, and
  the re-run of a client with no site (core/seo_newsite) is started with paid=False - its results pages, link counts
  and crawls are then "not measured" in the review until the owner runs the track himself.

Store: `seo_cycle:<client_id>`. Nothing here has run against production.
"""
from datetime import datetime, timedelta, timezone

SERVICE_NAME = "seo_cycle"
PREFIX = "seo_cycle:"
CYCLE_DAYS = 90                   # the same three months as core/quarter_goals.CYCLE_DAYS
DEMAND_MOVED = 0.2                # a topic's monthly searches moved when they changed by this share or more
RESEARCH_WAIT_MINUTES = 30        # a re-run of the research that has not finished in this long is reviewed without it
REVIEWS_PER_TICK = 1
KEPT_PERIODS = 8
MEASURED, NOT_MEASURED = "measured", "not_measured"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _israel(at: str) -> str:
    from core import seo_audit
    return seo_audit.israel_time(at)


def _when(at: str):
    try:
        moment = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _db():
    from agents.client_agent import _db as db
    return db()


def stored(client_id: int) -> dict:
    rows = _db().table("app_settings").select("value").eq("key", f"{PREFIX}{int(client_id)}").limit(1).execute().data or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _store(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": f"{PREFIX}{int(client_id)}", "value": value, "updated_at": _iso(_now())}, on_conflict="key").execute()


# ─── The picture of one moment ───────────────────────────────────────────────

def snapshot(audit_value: dict = None, research: dict = None, track: dict = None, at: str = "") -> dict:
    """What the cycle compares: the client's decided positions and site (from the stored audit, never a held one), the
    field (topics with their measured demand, who holds the first pages, the kinds of result), the plan, the state."""
    from core import organic_report, seo_audit
    at = at or _iso(_now())
    out = {"at": at, "at_israel": _israel(at)}
    latest = (audit_value or {}).get("latest") or {}
    held = seo_audit.held_reason(audit_value) if latest else ""
    if latest and not held:
        positions = {}
        for row in latest.get("positions") or []:
            seen = organic_report.standing(row)
            if seen["kind"] in (organic_report.DECIDED, organic_report.NOT_FOUND):
                positions[row.get("phrase")] = {"kind": seen["kind"], **({"position": seen["position"]} if "position" in seen else {}),
                                                **({"depth": seen["depth"]} if "depth" in seen else {})}
        pages = (latest.get("site_crawl") or {}).get("pages")
        out["audit"] = {"state": MEASURED, "built_at": latest.get("built_at"), "positions": positions,
                        "site_pages": len(pages) if isinstance(pages, list) else NOT_MEASURED}
    else:
        out["audit"] = {"state": NOT_MEASURED, "why": f"the stored audit is held ({held})" if held else "no audit is stored"}
    source = track if (track or {}).get("topics") else research
    topics, arenas = (source or {}).get("topics") or [], (source or {}).get("arena") or {}
    out["field"] = {"from": "new_site_track" if source is track and track else "research" if source else "",
                    "built_at": (source or {}).get("built_at") or "",
                    "topics": {t["topic"]: t["volume"] for t in topics if t.get("volume_state") != NOT_MEASURED and isinstance(t.get("volume"), int)},
                    "players": sorted({c["domain"] for a in arenas.values() if (a or {}).get("state") == MEASURED for c in a.get("comparable") or []}),
                    "result_types": {name: sorted((a.get("other_features") or []) if isinstance(a.get("other_features"), (list, dict)) else [])
                                     for name, a in arenas.items() if (a or {}).get("state") == MEASURED}}
    plan = []
    for page in ((track or {}).get("plan") or {}).get("pages") or []:
        plan.append({"id": f"page:{page['topic']}", "what": f"build the page for \"{page['lead']}\"", "wave": page.get("wave")})
    for step in ((research or {}).get("strategy") or {}).get("plan_90_days") or []:
        plan.append({"id": f"step:{step.get('order')}:{step.get('topic')}", "what": step.get("what"), "who_does": step.get("who_does")})
    out["plan"] = plan
    out["state"] = ((track or {}).get("state") or {}).get("state") or ""
    return out


def _load(client_id: int) -> tuple:
    from core import seo_audit, seo_method, seo_newsite
    def read(call):
        try:
            return call() or {}
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: a source of the snapshot was not read ({type(e).__name__})")
            return {}
    return read(lambda: seo_audit.stored(client_id)), read(lambda: seo_method.stored(client_id)), read(lambda: seo_newsite.stored(client_id))


# ─── The start of a period ───────────────────────────────────────────────────

def clean_goals(goals: list) -> list:
    out = []
    for n, goal in enumerate(goals or [], 1):
        if isinstance(goal, dict) and (goal.get("what") or goal.get("kind") or goal.get("metric")):
            out.append({**{k: v for k, v in goal.items() if k != "internal"}, "id": str(goal.get("id") or f"g{n}")})
    return out


def open_period(client_id: int, goals: list, directions: list = None, start: str = "", base: dict = None) -> dict:
    """Open the period that starts now (or at `start`: the day the goals were agreed). The baseline is the snapshot of
    that moment. `directions` are watched beyond the period and are marked as directions, not goals."""
    began = _when(start) or _now()
    value = stored(client_id)
    periods = list(value.get("periods") or [])
    if periods and not periods[-1].get("review") and _when(periods[-1].get("ends")) and _when(periods[-1]["ends"]) > began:
        return {"opened": False, "why": "a_period_is_open", "period": periods[-1]}
    if base is None:
        base = snapshot(*_load(client_id), at=_iso(began))
    period = {"n": len(periods) + 1, "starts": _iso(began), "ends": _iso(began + timedelta(days=CYCLE_DAYS)),
              "starts_israel": _israel(_iso(began)), "baseline": base, "goals": clean_goals(goals),
              "directions": [{**d, "is_goal": False} for d in directions or [] if isinstance(d, dict)]}
    value["periods"] = (periods + [period])[-KEPT_PERIODS:]
    _store(client_id, value)
    return {"opened": True, "period": period}


# ─── The comparison ──────────────────────────────────────────────────────────

def compare(start: dict, end: dict) -> dict:
    """What changed between two snapshots. Pure. A side that was not measured is said, never read as "no change"."""
    start, end = start or {}, end or {}
    out = {}
    a, b = start.get("audit") or {}, end.get("audit") or {}
    if a.get("state") == MEASURED and b.get("state") == MEASURED:
        moved, same, entered, left = [], [], [], []
        for phrase, now in (b.get("positions") or {}).items():
            was = (a.get("positions") or {}).get(phrase)
            if was is None:
                continue
            before, after = was.get("position"), now.get("position")
            if isinstance(before, int) and isinstance(after, int):
                (same if before == after else moved).append({"phrase": phrase, "from": before, "to": after, "by": before - after})
            elif isinstance(after, int):
                entered.append({"phrase": phrase, "to": after, "was": f"not found in the first {was.get('depth')}"})
            elif isinstance(before, int):
                left.append({"phrase": phrase, "from": before, "now": f"not found in the first {now.get('depth')}"})
        out["positions"] = {"state": MEASURED, "moved": sorted(moved, key=lambda m: -m["by"]), "unchanged": same, "entered": entered, "left": left,
                            "from_audit": a.get("built_at"), "to_audit": b.get("built_at")}
        pages = (a.get("site_pages"), b.get("site_pages"))
        out["site"] = ({"state": MEASURED, "pages_from": pages[0], "pages_to": pages[1]} if all(isinstance(p, int) for p in pages)
                       else {"state": NOT_MEASURED, "why": "the page count was not measured on both sides"})
    else:
        why = ("no usable audit at the start of the period" if a.get("state") != MEASURED else "no usable audit at the end of the period")
        out["positions"] = {"state": NOT_MEASURED, "why": why}
        out["site"] = {"state": NOT_MEASURED, "why": why}
    fa, fb = start.get("field") or {}, end.get("field") or {}
    if fa.get("topics") and fb.get("topics"):
        rose, fell = [], []
        for topic, now in fb["topics"].items():
            was = fa["topics"].get(topic)
            if isinstance(was, int) and was > 0 and abs(now - was) / was >= DEMAND_MOVED:
                (rose if now > was else fell).append({"topic": topic, "from": was, "to": now})
        types = [{"topic": t, "new": sorted(set(now) - set((fa.get("result_types") or {}).get(t) or []))}
                 for t, now in (fb.get("result_types") or {}).items() if t in (fa.get("result_types") or {})]
        out["field"] = {"state": MEASURED, "new_players": sorted(set(fb.get("players") or []) - set(fa.get("players") or [])),
                        "dropped_players": sorted(set(fa.get("players") or []) - set(fb.get("players") or [])),
                        "demand_rose": rose, "demand_fell": fell, "new_topics": sorted(set(fb["topics"]) - set(fa["topics"])),
                        "new_result_types": [t for t in types if t["new"]],
                        "players_basis": "the comparable sites on the first pages that were read on both sides"}
    else:
        out["field"] = {"state": NOT_MEASURED, "why": "the field was not measured on both sides (no research with measured topics)"}
    return out


def plan_report(planned: list, done: dict) -> list:
    """Every item of the plan at the start: done, or not done WITH THE REASON. `done` = {id: {"done": bool, "why": ""}};
    an item nobody reported on is "not reported" - never assumed done."""
    out = []
    for item in planned or []:
        got = (done or {}).get(item.get("id")) or {}
        out.append({"id": item.get("id"), "what": item.get("what"),
                    "state": "done" if got.get("done") is True else "not_done" if got.get("done") is False else "not_reported",
                    **({"why": got.get("why") or "no reason was recorded"} if got.get("done") is False else {})})
    return out


def goal_results(goals: list, end: dict, measured: dict = None) -> list:
    """Each agreed goal: met or missed with the measured number. A position goal is read from the decided positions of
    the end audit; any other goal from `measured` ({goal id: number or True/False}). Nothing measured = "not measured"."""
    positions = ((end or {}).get("audit") or {}).get("positions") or {}
    usable = ((end or {}).get("audit") or {}).get("state") == MEASURED
    out = []
    for goal in goals or []:
        row = {"id": goal.get("id"), "what": goal.get("what") or goal.get("kind") or goal.get("metric"), "target": goal.get("target_position", goal.get("target"))}
        given = (measured or {}).get(goal.get("id"))
        phrase, place = goal.get("phrase") or goal.get("topic"), goal.get("target_position")
        if isinstance(given, bool):
            row.update(met=given, measured="yes" if given else "no")
        elif isinstance(given, (int, float)) and goal.get("target") not in (None, ""):
            row.update(met=float(given) >= float(goal["target"]), measured=given)
        elif isinstance(place, int) and usable and phrase in positions:
            seen = positions[phrase]
            now = seen.get("position")
            row.update(met=isinstance(now, int) and now <= place, measured=now if isinstance(now, int) else f"not found in the first {seen.get('depth')}")
        else:
            row.update(met=None, state=NOT_MEASURED, why="nothing measured this goal at the end of the period")
        out.append(row)
    return out


def agreed_results(client_id: int) -> list:
    """The goals agreed in core/quarter_goals, evaluated by ITS OWN rule (the record a refund claim is settled from)."""
    from core import quarter_goals
    value = quarter_goals.agreed(client_id)
    if not value:
        return []
    return [{"id": f"quarter:{r['metric']}", "what": r["metric"], "target": r["target"], "threshold": r.get("threshold"),
             **({"met": r["met"], "measured": r["current"]} if r.get("measured") else
                {"met": None, "state": NOT_MEASURED, "why": "the current value could not be measured"})}
            for r in quarter_goals.evaluate(client_id, value)]


def build_review(period: dict, end: dict, done: dict = None, measured: dict = None, extra_goals: list = None, state_now: dict = None,
                 next_goals: list = None) -> dict:
    """THE REVIEW "what changed in three months", as data."""
    period = period or {}
    changed = compare(period.get("baseline"), end)
    own = goal_results(period.get("goals"), end, measured)
    results = own + list(extra_goals or [])
    agreed = [{"id": g.get("id"), "what": g.get("what") or g.get("kind") or g.get("metric")} for g in period.get("goals") or []]
    agreed += [{"id": g["id"], "what": g["what"]} for g in extra_goals or []]
    at = _iso(_now())
    return {"period": {k: period.get(k) for k in ("n", "starts", "ends")}, "built_at": at, "built_at_israel": _israel(at),
            "positions": changed["positions"], "site": changed["site"], "field": changed["field"],
            "plan": plan_report((period.get("baseline") or {}).get("plan"), done),
            "agreed_goals": agreed, "goals": results,
            "missed": [g for g in results if g.get("met") is False], "met": [g for g in results if g.get("met") is True],
            "not_measured": [g for g in results if g.get("met") is None],
            "directions": period.get("directions") or [],
            "state": {"at_start": (period.get("baseline") or {}).get("state") or "", "now": (state_now or {}).get("state") or (end or {}).get("state") or "",
                      "evidence": (state_now or {}).get("evidence") or [],
                      "moved_to_regular_track": (period.get("baseline") or {}).get("state") in ("A", "D") and (state_now or {}).get("state") in ("B", "C")},
            "next_goals": {"proposed": next_goals or [], "for": "owner: agreed with the client through the account manager"},
            "refund_rule": "the company's: this review reports the result; the account manager speaks about what follows"}


# ─── The end of a period ─────────────────────────────────────────────────────

def due(now: datetime = None) -> list:
    """The clients whose open period has ended: [{"client_id", "n", "ends"}], the oldest first."""
    now = now or _now()
    rows = _db().table("app_settings").select("key,value").like("key", PREFIX + "%").execute().data or []
    out = []
    for row in rows:
        value = row.get("value") if isinstance(row.get("value"), dict) else {}
        last = (value.get("periods") or [{}])[-1]
        ends = _when(last.get("ends"))
        if not ends or (last.get("review") or {}).get("built_at") or ends > now:
            continue
        try:
            out.append({"client_id": int(str(row["key"]).split(":", 1)[1]), "n": last.get("n"), "ends": last.get("ends"),
                        "rerun": last.get("rerun") or {}})
        except (ValueError, IndexError):
            continue
    return sorted(out, key=lambda r: r["ends"])


def _rerun(client_id: int, state: str) -> dict:
    """Run the research again at the end of a period: Keyword Planner and the thinking calls, NEVER a paid read (a
    scheduled job sends no paid call without the owner). The seam the tests replace."""
    from core import seo_method, seo_newsite
    opened = seo_newsite.run(client_id, paid=False) if state in ("A", "D") else seo_method.run(client_id)
    return {"started": bool(opened.get("started")), "run": (opened.get("run") or {}).get("id"), "kind": "new_site_track" if state in ("A", "D") else "research"}


def _classify(client_id: int) -> dict:
    from core import seo_method, seo_newsite
    inputs = seo_method._business_inputs(client_id)
    return seo_newsite.classify_state(seo_newsite.site_facts(client_id, inputs, False, (seo_newsite.stored(client_id) or {}).get("site_answer")))


def review_now(client_id: int, done: dict = None, measured: dict = None, next_goals: list = None, alert: bool = True) -> dict:
    """Build, review and store the review of the client's open period from what is stored NOW."""
    from core import seo_review
    value = stored(client_id)
    periods = value.get("periods") or []
    if not periods:
        return {"built": False, "why": "no_period"}
    period = periods[-1]
    audit_value, research, track = _load(client_id)
    end = snapshot(audit_value, research, track)
    try:
        state_now = _classify(client_id)
    except Exception as e:
        state_now = {"state": "unknown", "evidence": [f"the state could not be re-checked ({type(e).__name__})"]}
    try:
        extra = agreed_results(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the agreed quarter goals could not be evaluated ({type(e).__name__})")
        extra = []
    review = build_review(period, end, done, measured, extra, state_now, next_goals)
    review["review"] = seo_review.review_period(client_id, review, alert=alert)
    # THE OWNER'S RULING (2026-12-05): a finished review is stored for the owner ONLY. No client route reads it and
    # nothing announces it; he reads the first ones before any client sees one.
    review["released"] = False
    period["review"], period["end"] = review, end
    _store(client_id, value)
    return {"built": True, "signed": review["review"]["passed"], "review": review}


def run_due(now: datetime = None) -> dict:
    """THE END-OF-PERIOD TICK (one scheduled call a night): for at most REVIEWS_PER_TICK client whose period ended -
    first night: the research is run again; a later tick (when that run is stored, or RESEARCH_WAIT_MINUTES passed):
    the review is built, reviewed and stored for the owner. Never raises."""
    now = now or _now()
    out = {"rerun": [], "reviewed": [], "waiting": [], "errors": []}
    try:
        waiting = due(now)
    except Exception as e:
        return {"error": type(e).__name__}
    handled = 0
    for item in waiting:
        client_id = item["client_id"]
        try:
            asked = _when((item.get("rerun") or {}).get("at"))
            if not asked:
                if handled >= REVIEWS_PER_TICK:
                    out["waiting"].append(client_id)
                    continue
                handled += 1
                value = stored(client_id)
                state = ((value["periods"][-1].get("baseline") or {}).get("state")) or ""
                started = _rerun(client_id, state)
                value["periods"][-1]["rerun"] = {"at": _iso(now), **started}
                _store(client_id, value)
                out["rerun"].append(client_id)
            elif (now - asked) >= timedelta(minutes=RESEARCH_WAIT_MINUTES):
                got = review_now(client_id)
                out["reviewed"].append({"client_id": client_id, "signed": got.get("signed")})
            else:
                out["waiting"].append(client_id)
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: the end-of-period step failed ({type(e).__name__}: {str(e)[:160]})")
            out["errors"].append(client_id)
    return out


def owner_view(client_id: int) -> dict:
    return stored(client_id)
