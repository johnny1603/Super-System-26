#!/usr/bin/env bash
# The owner's ONE switch for client work on the paid SEO-data connector (admin setting dataforseo_enabled).
#   bash scripts/dataforseo_switch.sh status   # where it stands: the setting, the login, both
#   bash scripts/dataforseo_switch.sh on       # client work may use the connector (the SEO audit can run)
#   bash scripts/dataforseo_switch.sh off      # back off: nothing paid goes out for any client
# Turning it on sends nothing and starts no audit. Never prints the admin key. Run in Cloud Shell.
set -u

MODE="${1:-}"
case "$MODE" in
  status|on|off) ;;
  *) echo "Usage: bash scripts/dataforseo_switch.sh status|on|off"; exit 1 ;;
esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/dataforseo/switch"

AK=$(gcloud run services describe "$SERVICE" --region "$REGION" \
  --project="$PROJECT" --format=json 2>/dev/null | python3 -c '
import json, sys
try:
    spec = json.load(sys.stdin)["spec"]["template"]["spec"]
    env = spec["containers"][0].get("env", [])
except Exception:
    env = []
print(next((e.get("value", "") for e in env if e.get("name") == "ADMIN_KEY"), ""))
')
if [ -z "$AK" ]; then
  read -rsp "ADMIN_KEY not in Cloud Run env. Paste it (hidden), then Enter: " AK
  echo
fi
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

OUT=$(mktemp)
if [ "$MODE" = "status" ]; then
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
else
  VALUE="false"
  if [ "$MODE" = "on" ]; then VALUE="true"; fi
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" \
    -H "Content-Type: application/json" --data-binary "{\"on\": $VALUE}" "$URL")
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
    print("No readable answer (see the HTTP status above). Nothing is assumed changed.")
    sys.exit()
print(f"setting dataforseo_enabled: {'ON' if d.get('setting_on') else 'OFF'}")
print(f"vendor login present in Cloud Run: {d.get('login_present')}")
print(f"client work on the connector: {'ON' if d.get('enabled') else 'OFF'} (needs both)")
PY
rm -f "$OUT"
