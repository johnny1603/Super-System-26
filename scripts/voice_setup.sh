#!/usr/bin/env bash
# Voice (docs/VOICE.md): build or update the vendor-side voice agents from THE template in core/voice_agents, and set
# the voice settings. A vendor agent existing opens nothing: who may talk is decided per client (open ...).
#
#   bash scripts/voice_setup.sh              # DRY RUN: prints the body that would be sent (the header secret hidden)
#   bash scripts/voice_setup.sh run          # creates Itzik's agent, or updates the one we created
#   bash scripts/voice_setup.sh all          # DRY RUN for all eight agents
#   bash scripts/voice_setup.sh all run      # creates / updates all eight (Itzik + the seven client agents)
#   bash scripts/voice_setup.sh open 27      # the client ids voice is open for, comma-separated ("" = no client)
#   bash scripts/voice_setup.sh rate 0.0002  # what ONE vendor credit costs you in USD (for the money columns)
#   bash scripts/voice_setup.sh media-rate 0.01  # what ONE unit of the media vendor costs you in USD, on OUR account
#   bash scripts/voice_setup.sh credit 0.05  # what ONE uallak credit is worth in USD (the client's unit, core/spend)
#   bash scripts/voice_setup.sh cap 60       # the daily safety valve, minutes of conversation
#   bash scripts/voice_setup.sh model NAME   # the read-aloud speech model   (empty "" = the default in code)
#   bash scripts/voice_setup.sh agent-model NAME   # the conversation agent's speech model ("" = the vendor's default), then: run
#
# Needs the key first: bash scripts/set_elevenlabs_agents_key.sh. Never prints a key. Run in Cloud Shell.
set -u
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
  all)         if [ "$VALUE" = "run" ]; then BODY='{"dry_run": false, "agent": "all"}'; else BODY='{"dry_run": true, "agent": "all"}'; fi ;;
  open)        BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_open_client_ids": ",".join(p.strip() for p in sys.argv[1].split(",") if p.strip().isdigit())}}))' "$VALUE") ;;
  rate)        BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_usd_per_credit": float(sys.argv[1])}}))' "$VALUE") ;;
  media-rate)  BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"media_usd_per_credit": float(sys.argv[1])}}))' "$VALUE") ;;
  credit)      BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"usd_per_uallak_credit": float(sys.argv[1])}}))' "$VALUE") ;;
  cap)         BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_daily_minutes_cap": int(sys.argv[1])}}))' "$VALUE") ;;
  model)       BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_tts_model": sys.argv[1]}}))' "$VALUE") ;;
  agent-model) BODY=$(python3 -c 'import json,sys; print(json.dumps({"dry_run": True, "settings": {"voice_agent_tts_model": sys.argv[1]}}))' "$VALUE") ;;
  *) echo "Usage: bash scripts/voice_setup.sh [dry|run|all [run]|open IDS|rate N|media-rate N|credit N|cap N|model NAME|agent-model NAME]"; unset AK; exit 1 ;;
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
for name, one in (d.get("sync_all") or {}).items():
    if one.get("dry_run"):
        print(f"  {name:8} DRY RUN - would {one.get('would')}")
    elif one.get("ok"):
        print(f"  {name:8} OK: {one.get('did')} (id {one.get('agent_id')})")
    else:
        print(f"  {name:8} NOT DONE: {one.get('code')} {one.get('missing') or ''} {one.get('status') or ''} {one.get('vendor_said') or ''}")
s = d.get("sync") or {}
if "sync_all" in d:
    pass
elif s.get("dry_run"):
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
print(f"Voice is open for these clients only: {st.get('open_clients')}   (Itzik: the owner, admin session)")
for name, a in (st.get("agents") or {}).items():
    print(f"  {name:8} {a.get('audience'):6}  set up: {a.get('set_up')}  {a.get('synced_at') or ''}")
PY
rm -f "$OUT"
