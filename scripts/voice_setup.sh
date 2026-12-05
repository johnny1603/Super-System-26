#!/usr/bin/env bash
# Voice, stage 1 (docs/VOICE.md): build or update the vendor-side voice agent of Itzik from THE template in
# core/voice_agents, and set the voice settings.
#
#   bash scripts/voice_setup.sh              # DRY RUN: prints the body that would be sent (the header secret hidden)
#   bash scripts/voice_setup.sh run          # creates the agent, or updates the one we created
#   bash scripts/voice_setup.sh rate 0.0002  # what ONE vendor credit costs you in USD (for the money columns)
#   bash scripts/voice_setup.sh cap 60       # the daily safety valve, minutes of conversation
#   bash scripts/voice_setup.sh model NAME   # the read-aloud speech model   (empty "" = the default in code)
#   bash scripts/voice_setup.sh agent-model NAME   # the conversation agent's speech model ("" = the vendor's default), then: run
#
# Needs the key first: bash scripts/set_elevenlabs_agents_key.sh. Never prints a key. Run in Cloud Shell.
set -u
PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

MODE="${1:-dry}"
VALUE="${2:-}"
case "$MODE" in
  dry)         BODY='{"dry_run": true}' ;;
  run)         BODY='{"dry_run": false}' ;;
  rate)        BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_usd_per_credit": float(sys.argv[1])}}))' "$VALUE") ;;
  cap)         BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_daily_minutes_cap": int(sys.argv[1])}}))' "$VALUE") ;;
  model)       BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_tts_model": sys.argv[1]}}))' "$VALUE") ;;
  agent-model) BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_agent_tts_model": sys.argv[1]}}))' "$VALUE") ;;
  *) echo "Usage: bash scripts/voice_setup.sh [dry|run|rate N|cap N|model NAME|agent-model NAME]"; unset AK; exit 1 ;;
esac
if [ -z "$BODY" ]; then echo "That value could not be read. Nothing sent."; unset AK; exit 1; fi

OUT=$(mktemp)
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" --data "$BODY" "$BASE/api/admin/voice/setup")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above).")
    sys.exit()
if d.get("settings_saved"):
    print("Settings saved:", ", ".join(d["settings_saved"]))
s = d.get("sync") or {}
if s.get("dry_run"):
    print(f"DRY RUN - nothing was sent to the vendor. It would {s.get('would')} the agent with this body:")
    print(json.dumps(s.get("body"), ensure_ascii=False, indent=2))
elif s.get("ok"):
    print(f"OK: the voice agent was {s.get('did')} (id {s.get('agent_id')}).")
else:
    print("NOT DONE:", s.get("code"), s.get("missing") or "")
    if s.get("vendor_said"):
        print(f"The vendor answered {s.get('status')} and said, in its own words:")
        print(s["vendor_said"])
st = d.get("status") or {}
print(f"\nKey set on the service: {st.get('key_set')}   Our endpoint the agent calls: {st.get('llm_url')}")
for name, a in (st.get("agents") or {}).items():
    print(f"  {name:8} stage {a.get('stage')}  set up: {a.get('set_up')}  {a.get('synced_at') or ''}")
PY
rm -f "$OUT"
