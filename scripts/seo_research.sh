#!/usr/bin/env bash
# Uri's method for ONE client, for the owner's approval (docs/SEO-METHOD.md, core/seo_method).
#   bash scripts/seo_research.sh 27               # print what is stored (reads only)
#   bash scripts/seo_research.sh 27 run           # start a run: answers at once with a run id, then follows it
#   bash scripts/seo_research.sh 27 status        # where the run stands (free: stored rows only)
#   bash scripts/seo_research.sh 27 dropped       # what Keyword Planner did with each candidate left out (stored run only)
#   bash scripts/seo_research.sh 27 dropped ask   # ...and ask Keyword Planner NOW for exactly those phrases
#   bash scripts/seo_research.sh 27 cost          # what each metered run of the method cost
#   bash scripts/seo_research.sh 27 run as_new    # OWNER'S DRY RUN of the "no site" track: the client is treated as having no site
#                                                 # IT BUYS PAID READS when the paid search connector is on (see the cost it prints)
#   bash scripts/seo_research.sh 27 run as_new free   # the same dry run, buying NO paid read (arena and crawls = not measured)
#   bash scripts/seo_research.sh 27 as_new        # print the stored dry run again (reads only)
# A run reads what the stored audit may give, asks Google Keyword Planner through the client's account, and makes the
# thinking calls (metered under the client). It buys NO search read, tells the client nothing and changes nothing on
# a site. "dropped ask" costs no money: it counts in the client's daily Keyword Planner calls.
# Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-show}"
EXTRA="${3:-}"
USAGE="Usage: bash scripts/seo_research.sh CLIENT_ID [run [as_new] | as_new | status | dropped [ask] | cost]"
case "$ID" in ''|*[!0-9]*) echo "$USAGE"; exit 1 ;; esac
case "$MODE" in show|run|status|dropped|cost|as_new) ;; *) echo "$USAGE"; exit 1 ;; esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/seo-research/$ID"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
trap 'rm -f "$OUT"; unset AK' EXIT

stage_line() {
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
run = d.get("run") or {}
last = (run.get("stages") or [{}])[-1]
print(f"{run.get('state') or 'none'}|{run.get('stage') or '-'}|{last.get('at_israel') or ''}|{run.get('id') or ''}|{run.get('error') or ''}")
PY
}

# ── The "no site" track, as the owner's dry run (core/seo_newsite; docs/SEO-METHOD.md "The four starting points") ──
if [ "$MODE" = "as_new" ] || { [ "$MODE" = "run" ] && [ "$EXTRA" = "as_new" ]; }; then
  NURL="https://app.uallak.com/api/admin/seo-newsite/$ID"
  if [ "$MODE" = "run" ]; then
    echo "DRY RUN \"as new\": client $ID is treated as having NO SITE. Its site, its positions and its orders are ignored."
    echo "Stored apart from the real research. The client is told nothing; nothing is recorded anywhere else."
    echo "COST: 5 thinking calls on the top model + the reviewer's call when the checks pass (metered under the client),"
    echo "      Keyword Planner calls (no money; they count in the client's daily calls), and PAID READS through the"
    echo "      paid search connector whenever it is on: up to 13 live results pages, 2 link-count requests and 3"
    echo "      crawls of 50 pages (18 paid calls), inside the client's and the global daily ceilings. A read the"
    echo "      ceilings stop, or all of them when the connector is off, is stored as NOT MEASURED."
    PAID="true"; [ "${4:-}" = "free" ] && PAID="false"
    [ "$PAID" = "false" ] && echo "FREE: this run buys no paid read; the arena, the link strength and the competitor crawls will say NOT MEASURED."
    STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$NURL/run?as_new=true&paid=$PAID")
    echo "HTTP $STATUS"
    STARTED=$(python3 - "$OUT" <<'PY'
import json, sys
try:
    d = (json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {})
except Exception:
    d = {}
run = d.get("run") or {}
print(f"{'yes' if d.get('started') else 'no'}|{d.get('code') or ''}|{run.get('id') or ''}")
PY
)
    IFS='|' read -r OK CODE RUN <<< "$STARTED"
    if [ "$OK" != "yes" ]; then
      echo "The dry run did not start (${CODE:-no readable answer}). A run in flight blocks a new one for 20 minutes."
      exit 1
    fi
    echo "Run $RUN started. Checking every 20 seconds (a free read of the stored row)."
    LAST=""; STATE=""
    for _ in $(seq 1 45); do
      sleep 20
      curl -s -m 30 -o "$OUT" -H "X-Admin-Key: $AK" "$NURL/status?as_new=true" >/dev/null
      IFS='|' read -r STATE STAGE AT NOW ERR <<< "$(stage_line)"
      if [ "$STAGE" != "$LAST" ]; then echo "   $AT  $STAGE"; LAST="$STAGE"; fi
      if [ "$STATE" = "failed" ]; then echo "The run FAILED ($ERR)."; exit 1; fi
      if [ "$STATE" = "done" ]; then break; fi
    done
    if [ "$STATE" != "done" ]; then echo "Still running after 15 minutes. Print it later with: as_new"; exit 1; fi
  fi
  STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$NURL?as_new=true")
  echo "HTTP $STATUS"
  python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d or not d.get("status"):
    print("No dry run is stored for this client (or no readable answer). Run with: run as_new")
    sys.exit()
NM = "not measured"
st = d.get("state") or {}
print(f"\nDRY RUN, built {d.get('built_at_israel')} (Israel time), status: {d.get('status')}, working time {d.get('seconds')} s")
print(f"Ignored: {', '.join(d.get('ignored_in_dry_run') or []) or '-'}")
print(f"\n== THE STATE: {st.get('state')}")
for e in st.get("evidence") or []:
    print(f"   - {e}")
bt = d.get("business_type") or {}
print(f"   business type: {bt.get('type')} [{bt.get('basis')}] {bt.get('evidence')}")
ch = d.get("characterization") or {}
print(f"\n== THE CHARACTERIZATION (the gate needs: what is sold, to whom, the area served): "
      f"{'PASSED' if ch.get('passed') else 'STOPPED, MISSING: ' + ', '.join(ch.get('missing_required') or ch.get('missing') or [])}")
if ch.get("missing_helpful"):
    print(f"   helpful and missing (the research does not wait for them; asked later): {', '.join(ch['missing_helpful'])}")
for k, v in (ch.get("fields") or {}).items():
    print(f"   {k}: {v.get('value')}   [the owner said: \"{v.get('quote')}\"; {v.get('source')}]")
if ch.get("areas"):
    print(f"   areas named: {', '.join(ch['areas'])}")
if d.get("status") == "waiting_for_characterization":
    print("\nThe research did not start: the client file does not hold what it needs. Nothing below exists.")
    print("In a real run the account manager now opens the characterization with the client; a dry run asks nobody.")
    sys.exit()
pr = d.get("presence") or {}
br = pr.get("brand_read") or {}
print("\n== PRESENCE WITHOUT A SITE")
print(f"   social: connected {', '.join((pr.get('social') or {}).get('connected') or []) or '-'}; named in the client file: {len((pr.get('social') or {}).get('named') or [])}")
print(f"   the business name in Google: {br.get('state')}" + (f" ({br.get('why')})" if br.get("why") else ""))
for l in (br.get("listings") or []) + (br.get("other_sites") or []):
    print(f"      {l.get('position')}. {l.get('domain')} [{l.get('kind')}]" + (" carries the name" if l.get("carries_the_name") else ""))
if br.get("profile_block"):
    print(f"      a business-profile block seen: {br['profile_block'].get('seen')}")
print(f"   domain: {(pr.get('domain') or {}).get('state')} {(pr.get('domain') or {}).get('host') or ''}")
fp = d.get("field_picture") or {}
print("\n== THE FIELD PICTURE (every line: measured / stated_by_owner / uri_reading)")
for l in fp.get("lines") or []:
    print(f"   [{l.get('basis')}] {l.get('question')}: {l.get('text')}")
    print(f"        evidence: {' | '.join(str(e) for e in (l.get('evidence') or [])[:6])}")
for q, why in (fp.get("not_written") or {}).items():
    print(f"   NOT WRITTEN {q}: {why}")
print("\n== AUDIENCES")
by_aud = d.get("demand_by_audience") or {}
for a in d.get("audiences") or []:
    label = "STATED BY THE OWNER" if a.get("status") == "stated_by_owner" else f"{a.get('strength')}, {a.get('status')}"
    got = by_aud.get(a.get("key")) or {}
    print(f"{a.get('rank')}. {a.get('who')}  [{label}]   demand: {got.get('monthly_searches') if got.get('result') == 'found' else got.get('result')}")
    print(f"     {'the owner said' if a.get('stated_text') else 'evidence'}: {a.get('stated_text') or a.get('evidence')}")
arena = d.get("arena") or {}
print("\n== TOPICS (monthly searches: Google Keyword Planner) with ENTRY DIFFICULTY (can a new domain reach the first page within a year)")
for t in d.get("topics") or []:
    a = arena.get(t.get("topic")) or {}
    e = a.get("entry") or {}
    volume = NM if t.get("volume_state") == "not_measured" else t.get("volume")
    entry = f"{e.get('score')} ({e.get('first_page_within_a_year')})" if e else f"{NM}: {a.get('why')}"
    print(f"{str(volume):>9}  {t.get('intent'):8} {t.get('topic')}   entry: {entry}" + ("   LOCAL BLOCK" if a.get("local_block") else ""))
    for r in e.get("reasons") or []:
        print(f"              - {r}")
for area, got in (d.get("demand_by_area") or {}).items():
    print(f"   area {area}: {got.get('monthly_searches') if got.get('state') == 'measured' else NM}")
ar = d.get("arena_reads") or {}
print(f"   results pages asked: {ar.get('asked')}, measured: {ar.get('measured')}, suspect: {ar.get('suspect')}, link strength: {(d.get('links') or {}).get('state')} {(d.get('links') or {}).get('why') or ''}")
gaps = d.get("gaps") or {}
print(f"\n== WHAT THE COMPETITORS BUILT [{gaps.get('state')}] {gaps.get('why') or gaps.get('limit') or ''}")
for c in d.get("competitor_sites") or []:
    print(f"   {c.get('domain')}: {c.get('state')} {c.get('by_role') or c.get('why') or ''}")
for g in gaps.get("gaps") or []:
    print(f"   GAP: {g.get('topic')} ({g.get('volume')} a month): no dedicated page found on the sites read")
loc = d.get("local") or {}
print(f"\n== LOCAL: local intent {loc.get('local_intent')}; " + "; ".join(loc.get("evidence") or []))
print(f"   business profile in the brand-name read: {(loc.get('business_profile') or {}).get('seen', NM)}")
plan = d.get("plan") or {}
ss = plan.get("site_service") or {}
print("\n== THE PAGE MAP, IN WAVES" + ("" if ss.get("covered") else "   [REQUIRES A SITE SERVICE: the package covers no site]"))
print(f"   launch basis: {(plan.get('waves') or {}).get('launch_basis')}")
for s in plan.get("structure") or []:
    print(f"   every site: {s.get('page')} ({s.get('address')})")
for wave in ("launch", "months_2_3", "later"):
    rows = [p for p in plan.get("pages") or [] if p.get("wave") == wave]
    print(f"\n-- {wave}: {len(rows)} page(s)")
    for p in rows:
        print(f"{str(p.get('volume')):>9}  [{p.get('type')}] {p.get('topic')}   entry {p.get('entry_difficulty')}   {p.get('who_does')}" + ("   GAP" if p.get("gap") else ""))
        print(f"           {p.get('address')}   title: {p.get('title')}   data: {p.get('schema_type')}")
        print(f"           needs from the client: {', '.join(p.get('needs_from_client') or [])}")
for w in plan.get("waiting_for_volume") or []:
    print(f"   NO PAGE for {w.get('topic')}: {w.get('why')}")
print(f"   internal links: {len(plan.get('linking') or [])}")
for i in plan.get("items") or []:
    if i.get("action") != "new_page":
        print(f"   [{i.get('who_does')}] {i.get('what')}: {i.get('why') or ''}")
fr = d.get("frame") or {}
sg = d.get("strategy") or {}
print(f"\n== THE STRATEGY INSIDE THE PACKAGE (services: {', '.join(fr.get('services') or []) or '-'}; covers organic: {(fr.get('covers') or {}).get('organic')}, a site: {(fr.get('covers') or {}).get('website')})")
print(f"   INTERNAL, OWNER ONLY - budget stated at intake: {(fr.get('internal') or {}).get('marketing_budget_as_stated')}")
for s in sg.get("first_three_months") or []:
    print(f"   {s.get('order')}. {s.get('what')}   [covered by {s.get('covered_by')}]")
for o in sg.get("out_of_package") or []:
    print(f"   NOT IN THE PACKAGE: {o.get('what')}" + (f" (needs: {o.get('needs_service')})" if o.get("needs_service") else f" ({o.get('why')})"))
for t in sg.get("tracks") or []:
    print(f"   track {t.get('key')}: {t.get('takes')} -> {(t.get('opens') or {}).get('pages')} page(s)")
gl = d.get("goals") or {}
print("\n== PROPOSED 3-MONTH GOALS (only the kinds a new site may have)")
for g in gl.get("goals_3_months") or []:
    print(f"   [{g.get('kind')}] {g.get('what')}")
for g in gl.get("rejected") or []:
    print(f"   REJECTED: {g.get('what')}: {g.get('rejected')}")
for x in gl.get("directions_beyond") or []:
    print(f"   direction, NOT a goal: {x.get('topic')}")
print(f"   INTERNAL, OWNER ONLY: {(gl.get('internal') or {}).get('aims')}")
rv = d.get("review") or {}
print(f"\n== THE REVIEWER: {'SIGNED' if rv.get('passed') else 'NOT SIGNED'}")
for r in rv.get("reasons") or []:
    print(f"  - [{r.get('check')}] {r.get('reason')}")
pp = (d.get("proposal") or {})
page = pp.get("page") or {}
print(f"\n== THE PROPOSAL (data layer; signed: {pp.get('signed')})")
print(f"   headline: {page.get('headline')}")
print(f"   part A, the market today: {page.get('part_a')}")
print(f"   part B, the proposal: {page.get('part_b')}")
for k, why in ((pp.get("owner") or {}).get("hidden") or {}).items():
    print(f"   hidden {k}: {why}")
PY
  exit 0
fi

if [ "$MODE" = "status" ] || [ "$MODE" = "cost" ]; then
  Q=""; [ "$MODE" = "cost" ] && Q="?cost=true"
  STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL/status$Q")
  echo "HTTP $STATUS"
  python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
run = d.get("run") or {}
if not run:
    print("No run is recorded for this client.")
else:
    print(f"Run {run.get('id')}: {run.get('state')}   stage: {run.get('stage')}   started {run.get('started_at_israel')} (Israel time)"
          + ("   STALE: it did not finish; a new run is allowed" if d.get("stale") else ""))
    for s in run.get("stages") or []:
        print(f"   {s.get('at_israel')}  {s.get('stage')}")
    if run.get("error"):
        print(f"   failed: {run.get('error')}")
    print(f"   stored so far: {', '.join(d.get('stored_so_far') or []) or '-'}")
cost = d.get("cost")
if cost is not None:
    print(f"\n== METERED COST of the method's runs for this client (model calls, from their own token counts; Keyword Planner costs no money)")
    if not cost.get("latest"):
        print("   No metered run is recorded for this client.")
    for r in cost.get("latest") or []:
        print(f"   {r.get('at')}  {r.get('usd')} USD (about {r.get('ils')} ILS)   {r.get('calls')} metered call(s)")
    print("   Runs before 2026-12-05 were all metered under one reference: one line holds them together.")
PY
  exit 0
fi

if [ "$MODE" = "dropped" ]; then
  Q=""; [ "$EXTRA" = "ask" ] && Q="?ask=true"
  STATUS=$(curl -s -m 280 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL/dropped$Q")
  echo "HTTP $STATUS"
  python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
rows = d.get("candidates") or []
print(f"\nStored run built {d.get('built_at_israel')} (Israel time). Candidates in no topic: {len(rows)}")
print(f"Ideas calls answered: {d.get('ideas_states')}   volumes call: {d.get('volumes_state')} {d.get('volumes_detail') or ''}")
calls = d.get("planner_calls")
if calls:
    print(f"Keyword Planner calls of the run: {calls.get('made')} made, {calls.get('failed')} failed, "
          f"{calls.get('stopped_by_our_ceiling')} stopped by our own daily ceiling")
old = d.get("old_run")
if old:
    print(f"\nTHIS RUN DID NOT KEEP WHAT KEYWORD PLANNER RETURNED PER CANDIDATE.")
    print(f"   seeds: {old.get('seeds')}   sent to Keyword Planner: {old.get('seeds_sent_to_keyword_planner')}   NEVER SENT: {old.get('seeds_never_sent')}")
    print(f"   why: {old.get('why')}")
    print(f"   exact read of the dropped candidates: {old.get('exact_read_of_dropped')}")
asked = d.get("asked_now")
if asked:
    print(f"\nASKED KEYWORD PLANNER NOW ({asked.get('at_israel')} Israel time; {asked.get('source')}):")
print()
for c in rows:
    now = c.get("keyword_planner_now")
    line = f"   {c.get('phrase')}"
    if now:
        line += f"   -> NOW: {now.get('returned')}" + (f" ({now.get('volume')})" if now.get("volume") is not None else "") + (f" [{now.get('detail')}]" if now.get("detail") else "")
    print(line)
    print(f"        stored run: {c.get('stored_run_says')}" + (f"   [{c.get('detail')}]" if c.get("detail") else ""))
if not asked and rows:
    print("\nTo see what Keyword Planner returns for each of them now: bash scripts/seo_research.sh ID dropped ask")
PY
  exit 0
fi

if [ "$MODE" = "run" ]; then
  STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL/run")
  echo "HTTP $STATUS"
  STARTED=$(python3 - "$OUT" <<'PY'
import json, sys
try:
    body = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    body = {}
d = body.get("data") or {}
run = d.get("run") or {}
print(f"{'yes' if d.get('started') else 'no'}|{d.get('code') or ''}|{run.get('id') or ''}|{run.get('stage') or ''}|{run.get('started_at_israel') or ''}")
PY
)
  IFS='|' read -r OK CODE RUN STAGE AT <<< "$STARTED"
  if [ "$OK" != "yes" ]; then
    if [ "$CODE" = "run_in_flight" ]; then
      echo "REFUSED (run_in_flight): run $RUN is in flight since $AT (Israel time), stage: $STAGE. Follow it with: status"
    else
      echo "The run did not start (no readable answer)."
    fi
    exit 1
  fi
  echo "Run $RUN started. Checking every 20 seconds (a free read of the stored row)."
  LAST=""
  for _ in $(seq 1 45); do
    sleep 20
    curl -s -m 30 -o "$OUT" -H "X-Admin-Key: $AK" "$URL/status" >/dev/null
    IFS='|' read -r STATE STAGE AT NOW ERR <<< "$(stage_line)"
    if [ "$STAGE" != "$LAST" ]; then echo "   $AT  $STAGE"; LAST="$STAGE"; fi
    if [ "$NOW" != "$RUN" ]; then echo "Another run replaced this one."; exit 1; fi
    if [ "$STATE" = "failed" ]; then echo "The run FAILED ($ERR). The last finished research is unchanged."; exit 1; fi
    if [ "$STATE" = "done" ]; then break; fi
  done
  if [ "$STATE" != "done" ]; then echo "Still running after 15 minutes. Follow it with: status"; exit 1; fi
fi

STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d or not d.get("status"):
    print("Nothing stored for this client yet (or no readable answer). Run with: run")
    sys.exit()
review = d.get("review") or {}
state = d.get("audit_state") or {}
print(f"\nStatus: {d.get('status')}   built {d.get('built_at_israel')} (Israel time)   audit used: {d.get('audit_used')}")
if state.get("held"):
    print(f"THE STORED AUDIT IS HELD ({state.get('reason')}). Used from it: {', '.join(state.get('used') or []) or 'nothing'}. "
          f"NOT used: {', '.join(state.get('not_used') or [])}.")
elif state.get("state") == "none":
    print("NO AUDIT IS STORED: nothing here stands on a position read.")
print(f"Reviewer: {'SIGNED' if review.get('passed') else 'NOT SIGNED'}")
for r in review.get("reasons") or []:
    print(f"  - [{r.get('check')}] {r.get('reason')}")
b = d.get("business") or {}
print("\n== THE BUSINESS")
print(b.get("picture") or "(no picture)")
print((b.get("sales_seen") or {}).get("line") or "")
print(f"read: {', '.join(b.get('sources_read') or []) or '-'}   NOT read: {', '.join(b.get('not_read') or []) or '-'}   "
      f"lines the owner stated in the brief: {b.get('stated_lines_read')}")
print("\n== AUDIENCES (what the owner stated first; the rest are hypotheses until the client confirms)")
by_aud = d.get("demand_by_audience") or {}
for a in d.get("audiences") or []:
    label = "STATED BY THE OWNER" if a.get("status") == "stated_by_owner" else f"{a.get('strength')}, {a.get('status')}"
    print(f"{a.get('rank')}. {a.get('who')}  [{label}]")
    print(f"     why: {a.get('why')}")
    print(f"     {'the owner said' if a.get('stated_text') else 'evidence'}: {a.get('stated_text') or a.get('evidence')}")
    got = by_aud.get(a.get("key")) or {}
    if got:
        if got.get("result") == "found":
            print(f"     demand: {got.get('monthly_searches')} monthly searches in {len(got.get('topics') or [])} topic(s)")
        else:
            said = "NO DEMAND FOUND" if got.get("result") == "no_demand_found" else "DEMAND NOT MEASURED (the calls failed)"
            print(f"     demand: {said}. Tried {len(got.get('seeds_tried') or [])} seed(s): {' | '.join(got.get('seeds_tried') or [])}")
            print(f"             Keyword Planner returned {got.get('ideas_returned')} idea(s), {got.get('measured_phrases')} with a volume that fits")
known = d.get("known_phrases") or []
print(f"\n== PHRASES THE BUSINESS ALREADY HAS (agreed / found): {len(known)} - each is a seed and stands in a topic")
for k in known:
    print(f"   {k.get('phrase')}   [{k.get('origin')}; volume in the audit: {k.get('volume') if k.get('volume') is not None else 'not measured'}]")
print("\n== TOPICS (monthly searches: Google Keyword Planner, Israel, Hebrew)")
for t in d.get("topics") or []:
    volume = "not meas." if t.get("volume_state") == "not_measured" else t.get("volume")
    print(f"{str(volume):>9}  {t.get('intent'):8} {t.get('topic')}   [audience: {t.get('audience') or '-'}; fit: {t.get('fit')}"
          + (f" - {t.get('fit_reason')}" if t.get("fit_reason") else "") + ("; KNOWN" if t.get("known") else "") + "]")
    print(f"           {' | '.join(t.get('phrases') or [])}")
names = {"defend": "DEFEND (ranking 1-3)", "quick_wins": "QUICK WINS (ranking 4-20)", "new_territory": "NEW TERRITORY",
         "not_determined": "TOPICS WHOSE GROUP IS NOT DETERMINED"}
gs = d.get("groups_state") or {}
print("\n== PROPOSED PHRASE LIST")
for key, title in names.items():
    rows = (d.get("phrase_groups") or {}).get(key) or []
    if key == "not_determined" and not rows:
        continue
    if gs.get(key):
        print(f"\n-- {title}: {gs[key].upper()}")
        continue
    print(f"\n-- {title}: {len(rows)} topic(s)")
    for r in rows:
        volume = "not meas." if r.get("volume_state") == "not_measured" else r.get("volume")
        print(f"{str(volume):>9}  {r.get('lead')}   ({r.get('intent')}; topic: {r.get('topic')})")
calls = d.get("planner_calls") or {}
if calls:
    print(f"\n== KEYWORD PLANNER CALLS OF THIS RUN: {calls.get('made')} made, {calls.get('failed')} failed, "
          f"{calls.get('stopped_by_our_ceiling')} stopped by our own daily ceiling"
          + ("   -> THE RUN WAS CUT SHORT: what failed is listed as not measured" if calls.get("cut_short") else ""))
dropped = d.get("dropped") or []
print(f"\n== DROPPED: {len(dropped)} - a volume was MEASURED and is below {d.get('min_volume')}   (close variants merged: {d.get('merged_variants')})")
print("   " + " | ".join(f"{x.get('phrase', '')} ({x.get('volume')})" for x in dropped[:80]))
blind = d.get("not_measured") or []
print(f"\n== NOT MEASURED: {len(blind)} - still candidates, asked again in the next run (never treated as zero)")
for x in blind[:120]:
    print(f"   {x.get('phrase')}   [{x.get('origin')}; Keyword Planner: {x.get('planner')}" + (f"; {x.get('detail')}" if x.get("detail") else "") + "]")
out = d.get("not_fitting") or []
if out:
    print(f"\n== MEASURED BUT LEFT OUT, does not fit what the business sells: {len(out)}")
    for x in out:
        print(f"   {x.get('phrase')} ({x.get('volume')}): {x.get('why')}")
blind = d.get("not_measured_arena") or []
if blind:
    why = "the stored audit is held" if state.get("held") else "the stored audit did not read their leading phrase"
    print(f"\n== ARENA NOT MEASURED for {len(blind)} topic(s): {why}")
    print("   " + " | ".join(blind))
hosts = d.get("hosts") or {}
print("\n== HOSTS OF THE CLIENT (one list for the audit, the comparison and the research)")
for h in hosts.get("rows") or []:
    print(f"   {h.get('host'):40} {h.get('kind'):20} {'OWN' if h.get('own') else 'not the client'}   redirects to: {h.get('redirects_to') or '-':25} "
          f"canonical: {h.get('canonical_host') or '-'}   [{h.get('state')}; seen in: {h.get('seen_in')}]")
inv = d.get("inventory_summary") or {}
print(f"\n== PAGE INVENTORY [{inv.get('state')}]: {inv.get('by_role')}")
for c in inv.get("cannibalisation") or []:
    print(f"   same topic \"{c.get('topic')}\": " + " , ".join(p.get("url", "") for p in c.get("pages") or []))
caps = d.get("capabilities") or {}
print(f"\n== WHAT THE SYSTEM CAN CHANGE ON THIS SITE (platform: {caps.get('platform')})")
for name, c in (caps.get("changes") or {}).items():
    print(f"   {name:18} {str(c.get('can')):8} {c.get('note')}")
print("\n== FIRST 90 DAYS (every action: its topic, its page, who can do it on this site)")
for p in d.get("plan_90_days") or []:
    print(f"   {p.get('order'):>2}. weeks {p.get('weeks'):5} [{p.get('section')}] {p.get('what')}")
    print(f"        topic: {p.get('topic')}   page: {p.get('target_page')}   [{p.get('who_does')}]" + ("   TOP PRIORITY" if p.get("priority") == "top" else ""))
for section, why in (d.get("plan_notes") or {}).items():
    print(f"   ({section}: {why})")
internal = d.get("internal") or {}
print(f"\n== INTERNAL, OWNER ONLY: proposed 3-month goals (buffer {internal.get('buffer')})")
for g in internal.get("goals_3_months") or []:
    print(f"   {g.get('topic')}: from {g.get('from')} to {g.get('internal_target')} (with buffer: {g.get('with_buffer')}) - {g.get('basis')}")
if internal.get("missing"):
    print(f"   NO GOAL CAN BE COMPUTED: {internal.get('missing')}")
print(f"\nWorking time: {d.get('seconds')} s")
PY
