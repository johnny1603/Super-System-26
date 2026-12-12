#!/usr/bin/env bash
# READ ONLY: which actions each agent's WRITTEN chat offers one client right now, on the running version, and what a
# VOICE call can do with each (core/voice_capabilities). No model call, nothing stored.
#   bash scripts/agent_capabilities.sh 27                 # is create_music offered, per agent
#   bash scripts/agent_capabilities.sh 27 create_music all   # also the full list per agent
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
ACTION="${2:-create_music}"
FULL="${3:-}"
case "$CLIENT" in
  ""|*[!0-9]*) echo "Usage: bash scripts/agent_capabilities.sh CLIENT_ID [action_name] [all]"; unset AK; exit 1 ;;
esac
case "$ACTION" in
  *[!a-z0-9_]*) echo "An action name is lower-case letters, digits and _."; unset AK; exit 1 ;;
esac

OUT=$(mktemp)
STATUS=$(curl -s -m 90 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/agent-capabilities/$CLIENT?action=$ACTION")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" "$FULL" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above). HTTP 404 = this version is not deployed yet.")
    sys.exit()
full = sys.argv[2] == "all"
name = d.get("looked_for")
print(f"\nAction '{name}': exists in the running code: {d.get('looked_for_exists_in_code')}; "
      f"meant for: {d.get('looked_for_personas')}")
if not d.get("state_read"):
    print(f"THE ACCOUNT STATE COULD NOT BE READ ({d.get('error')}): a written turn right now would carry NO action list.")
print("\n== Written chat, per agent (the same list a voice call carries):")
for persona, p in (d.get("personas") or {}).items():
    mark = "YES" if p.get("has") else "no"
    print(f"  {p.get('agent'):8} ({persona:8}) offers {p.get('count'):3} actions; '{name}': {mark}")
    if full:
        for a in p.get("actions") or []:
            print(f"      {a.get('name'):38} {a.get('in_a_call')}")
op = d.get("operator") or {}
if op.get("error"):
    print(f"\nThe operator's tools were not read ({op['error']}).")
else:
    print(f"\n== The operator: {len(op.get('written') or [])} tools in writing, {len(op.get('in_a_call') or [])} in a call.")
    print("   In writing only: " + ", ".join(op.get("written_only") or []))
print("\nIn a call: an agent can OPEN any card above; nothing that needs a yes RUNS until the button is clicked in the "
      "written chat. Run with 'all' to see each action's behaviour in a call.")
PY
rm -f "$OUT"
