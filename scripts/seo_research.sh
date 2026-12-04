#!/usr/bin/env bash
# Uri's method for ONE client, for the owner's approval (docs/SEO-METHOD.md, core/seo_method).
#   bash scripts/seo_research.sh 27          # print what is stored (reads only)
#   bash scripts/seo_research.sh 27 run      # run the method now, then print
# A run reads the STORED audit, asks Google Keyword Planner through the client's account, and makes the thinking
# calls (metered under the client). It buys NO search read, tells the client nothing and changes nothing on a site.
# Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-show}"
case "$ID" in ''|*[!0-9]*) echo "Usage: bash scripts/seo_research.sh CLIENT_ID [run]"; exit 1 ;; esac
case "$MODE" in show|run) ;; *) echo "Usage: bash scripts/seo_research.sh CLIENT_ID [run]"; exit 1 ;; esac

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
if [ "$MODE" = "run" ]; then
  echo "Running the method for client $ID (a few minutes)..."
  STATUS=$(curl -s -m 290 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL/run")
else
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
fi
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("Nothing stored for this client yet (or no readable answer). Run with: run")
    sys.exit()
review = d.get("review") or {}
print(f"\nStatus: {d.get('status')}   built {d.get('built_at_israel')} (Israel time)   audit used: {d.get('audit_used')}")
print(f"Reviewer: {'SIGNED' if review.get('passed') else 'NOT SIGNED'}")
for r in review.get("reasons") or []:
    print(f"  - [{r.get('check')}] {r.get('reason')}")
b = d.get("business") or {}
print("\n== THE BUSINESS")
print(b.get("picture") or "(no picture)")
print(f"read: {', '.join(b.get('sources_read') or []) or '-'}   NOT read: {', '.join(b.get('not_read') or []) or '-'}")
print("\n== AUDIENCE HYPOTHESES (ranked; each a hypothesis until the client confirms)")
for a in d.get("audiences") or []:
    print(f"{a.get('rank')}. {a.get('who')}  [{a.get('strength')}, {a.get('status')}]")
    print(f"     why: {a.get('why')}")
    print(f"     evidence: {a.get('evidence')}")
print("\n== TOPICS (monthly searches: Google Keyword Planner, Israel, Hebrew)")
for t in d.get("topics") or []:
    print(f"{t.get('volume'):>7}  {t.get('intent'):8} {t.get('topic')}   [audience: {t.get('audience') or '-'}; fit: {t.get('fit')}]")
    print(f"         {' | '.join(t.get('phrases') or [])}")
names = {"defend": "DEFEND (ranking 1-3)", "quick_wins": "QUICK WINS (ranking 4-20)", "new_territory": "NEW TERRITORY"}
print("\n== PROPOSED PHRASE LIST")
for key, title in names.items():
    rows = (d.get("phrase_groups") or {}).get(key) or []
    print(f"\n-- {title}: {len(rows)} topic(s)")
    for r in rows:
        print(f"{r.get('volume'):>7}  {r.get('lead')}   ({r.get('intent')}; topic: {r.get('topic')})")
dropped = d.get("dropped") or []
print(f"\n== DROPPED, no measured volume: {len(dropped)}   (close variants merged: {d.get('merged_variants')})")
print("   " + " | ".join(x.get("phrase", "") for x in dropped[:80]))
blind = d.get("not_measured_arena") or []
if blind:
    print(f"\n== ARENA NOT MEASURED for {len(blind)} topic(s): the stored audit did not read their leading phrase")
    print("   " + " | ".join(blind))
hosts = d.get("hosts") or {}
print("\n== HOSTS OF THE CLIENT")
for h in hosts.get("rows") or []:
    print(f"   {h.get('host'):40} {h.get('kind'):20} redirects to: {h.get('redirects_to') or '-':25} canonical: {h.get('canonical_host') or '-'}   [{h.get('state')}]")
inv = d.get("inventory_summary") or {}
print(f"\n== PAGE INVENTORY [{inv.get('state')}]: {inv.get('by_role')}")
for c in inv.get("cannibalisation") or []:
    print(f"   same topic \"{c.get('topic')}\": " + " , ".join(p.get("url", "") for p in c.get("pages") or []))
caps = d.get("capabilities") or {}
print(f"\n== WHAT THE SYSTEM CAN CHANGE ON THIS SITE (platform: {caps.get('platform')})")
for name, c in (caps.get("changes") or {}).items():
    print(f"   {name:18} {str(c.get('can')):8} {c.get('note')}")
print("\n== FIRST 90 DAYS")
for p in d.get("plan_90_days") or []:
    print(f"   {p.get('order'):>2}. weeks {p.get('weeks'):5} {p.get('what')}   [{p.get('who_does')}]")
internal = d.get("internal") or {}
print(f"\n== INTERNAL, OWNER ONLY: proposed 3-month goals (buffer {internal.get('buffer')})")
for g in internal.get("goals_3_months") or []:
    print(f"   {g.get('topic')}: from {g.get('from')} to {g.get('internal_target')} (with buffer: {g.get('with_buffer')}) - {g.get('basis')}")
print(f"\nWorking time: {d.get('seconds')} s")
PY
rm -f "$OUT"
