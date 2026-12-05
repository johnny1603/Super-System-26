#!/usr/bin/env bash
# Reset ONE client's deep characterization so it can be run again from the start (core/intake_reset,
# mode "characterization"). Clears only the characterization answers and the conversation's state. It never
# touches a connection, a stored key, a chosen property (Search Console, Analytics), the brand brief, the
# organic plan or the chat history. A copy of every removed row is stored first.
#
#   bash scripts/characterization_reset.sh 27                  # READS ONLY: what would be cleared
#   bash scripts/characterization_reset.sh 27 run              # the reset
#   bash scripts/characterization_reset.sh 27 run goals        # ... and the agreed goals too
#   bash scripts/characterization_reset.sh 27 run goals cold   # ... and a cold start: what is written in the
#                                                              #     brief is asked again (the brief is not changed)
# Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-plan}"
case "$ID" in ''|*[!0-9]*) echo "Usage: bash scripts/characterization_reset.sh CLIENT_ID [run] [goals] [cold]"; exit 1 ;; esac
case "$MODE" in plan|run) ;; *) echo "Usage: bash scripts/characterization_reset.sh CLIENT_ID [run] [goals] [cold]"; exit 1 ;; esac
GOALS=false; COLD=false
for word in "${3:-}" "${4:-}"; do
  case "$word" in goals) GOALS=true ;; cold) COLD=true ;; '') ;; *) echo "Unknown word: $word (goals | cold)"; exit 1 ;; esac
done

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/characterization-reset/$ID"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read, nothing changed."
  exit 1
fi

OUT=$(mktemp)
if [ "$MODE" = "plan" ]; then
  STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
else
  BODY="{\"confirm\":\"reset intake $ID\",\"include_goals\":$GOALS,\"cold_start\":$COLD}"
  STATUS=$(curl -s -m 90 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" -d "$BODY" "$URL")
fi
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" "$MODE" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer - nothing is known to have changed.")
elif sys.argv[2] == "plan":
    o = d.get("characterization_only") or {}
    print("READ ONLY - nothing changed. A characterization-only reset would clear:")
    print(f"  characterised mark: {o.get('characterised_mark')}   captured answers: {o.get('captured_facts')}")
    print(f"  figures recorded for the goals: {', '.join(o.get('recorded_figures') or []) or 'none'}")
    print(f"  conversation state: {'yes' if o.get('conversation_state') else 'none'}   stored pre-scan: {'yes' if o.get('prescan') else 'none'}")
    g = ((o.get('optional') or {}).get('include_goals') or {}).get('agreed_goals') or {}
    print(f"  with 'goals': the goals agreed {str(g.get('agreed_at') or '')[:10] or '- none agreed'}")
    print(f"  cold start currently on: {'YES' if o.get('cold_start_on') else 'no'}")
    print("Never touched: " + "; ".join(o.get("never_touched") or []))
    s = d.get("intake_can_start") or {}
    print("The characterization can open afterwards." if s.get("ready") else f"The characterization can NOT open: {s.get('reason')} {s.get('missing') or ''}")
else:
    x = d.get("did") or {}
    print(f"Reset done at {d.get('reset_at')}: characterised mark {x.get('characterised_mark')}, captured answers {x.get('captured_facts')}, "
          f"figures {'cleared' if x.get('recorded_figures') else 'none'}, goals {'removed' if x.get('agreed_goals') else 'kept'}, "
          f"cold start {'ON' if x.get('cold_start') else 'off'}.")
    print("Connections, chosen properties and the brief: UNCHANGED (compared before and after)." if d.get("kept_unchanged")
          else "SOMETHING THAT MUST NOT MOVE DID: " + "; ".join(d.get("moved") or []))
    if d.get("still_marked"):
        print("The client is STILL marked characterised - the reset did not complete.")
    s = d.get("intake_can_start") or {}
    print("The characterization can open now." if s.get("ready") else f"The characterization can NOT open: {s.get('reason')} {s.get('missing') or ''}")
PY
rm -f "$OUT"
