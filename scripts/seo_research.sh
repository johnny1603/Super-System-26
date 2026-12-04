#!/usr/bin/env bash
# Uri's method for ONE client, for the owner's approval (docs/SEO-METHOD.md, core/seo_method).
#   bash scripts/seo_research.sh 27               # print what is stored (reads only)
#   bash scripts/seo_research.sh 27 run           # start a run: answers at once with a run id, then follows it
#   bash scripts/seo_research.sh 27 status        # where the run stands (free: stored rows only)
#   bash scripts/seo_research.sh 27 dropped       # what Keyword Planner did with each candidate left out (stored run only)
#   bash scripts/seo_research.sh 27 dropped ask   # ...and ask Keyword Planner NOW for exactly those phrases
#   bash scripts/seo_research.sh 27 cost          # what each metered run of the method cost
# A run reads what the stored audit may give, asks Google Keyword Planner through the client's account, and makes the
# thinking calls (metered under the client). It buys NO search read, tells the client nothing and changes nothing on
# a site. "dropped ask" costs no money: it counts in the client's daily Keyword Planner calls.
# Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-show}"
EXTRA="${3:-}"
USAGE="Usage: bash scripts/seo_research.sh CLIENT_ID [run | status | dropped [ask] | cost]"
case "$ID" in ''|*[!0-9]*) echo "$USAGE"; exit 1 ;; esac
case "$MODE" in show|run|status|dropped|cost) ;; *) echo "$USAGE"; exit 1 ;; esac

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
