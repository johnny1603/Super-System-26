#!/usr/bin/env bash
# DRY RUN: what ONE agent would answer one client right now to one message - the real turn (same prompt, data,
# history, model), but nothing is stored, no card is opened, no alert is raised. Costs one model turn.
#   bash scripts/agent_turn_check.sh 27                                   # Lior, "I want a theme song for the brand"
#   bash scripts/agent_turn_check.sh 27 media "אני רוצה שיר נושא למותג"
#   bash scripts/agent_turn_check.sh 27 general "..."                     # personas: general google meta website media
# Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

CLIENT="${1:-}"
PERSONA="${2:-media}"
MESSAGE="${3:-אני רוצה שיר נושא למותג}"
case "$CLIENT" in
  ""|*[!0-9]*) echo "Usage: bash scripts/agent_turn_check.sh CLIENT_ID [persona] [message]"; unset AK; exit 1 ;;
esac
case "$PERSONA" in
  general|google|meta|website|media) ;;
  *) echo "persona is one of: general google meta website media"; unset AK; exit 1 ;;
esac

BODY=$(mktemp)
OUT=$(mktemp)
python3 - "$PERSONA" "$MESSAGE" > "$BODY" <<'PY'
import json, sys
print(json.dumps({"persona": sys.argv[1], "message": sys.argv[2]}, ensure_ascii=False))
PY
STATUS=$(curl -s -m 280 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" \
  --data-binary "@$BODY" "$BASE/api/admin/agent-turn-check/$CLIENT")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above). HTTP 404 = this version is not deployed yet.")
    sys.exit()
a = d.get("answer") or {}
print(f"\nAsked the {d.get('persona')} chat: {d.get('message')}")
if a.get("error"):
    print(f"The turn failed ({a['error']}).")
else:
    print(f"\nHe would answer:\n  {a.get('reply')}")
    print(f"\nCard he would open:        {a.get('proposed_action') or 'NONE'}")
    print(f"Gap he flagged:            {a.get('capability_gap') or 'none'}")
    print(f"Corrected by the second look (he flagged a gap for what this action does): {a.get('second_look') or 'no'}")
t = d.get("thread") or {}
if t.get("error"):
    print(f"\nThe thread was not read ({t['error']}).")
else:
    print(f"\nHis thread today: {t.get('messages_in_todays_window')} messages; "
          f"{t.get('his_lines_saying_not_yet_or_getting_it_sorted')} of his own lines say 'not yet' / 'getting it sorted'; "
          f"{t.get('earlier_days_summaries')} earlier-day summaries.")
print(f"Answers recorded as owed in this chat, by status: {d.get('owed_answers') or 'none'}")
PY
rm -f "$OUT" "$BODY"
