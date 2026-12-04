#!/usr/bin/env bash
# Hold one client's stored SEO audit ("held, measurement unreliable"), or lift a hold the owner set.
#   bash scripts/seo_audit_hold.sh 27              # hold: the client is not shown it, no agent quotes its positions
#   bash scripts/seo_audit_hold.sh 27 release      # lift the hold
# Nothing is deleted and nothing is sent to a vendor or to the client. An audit read before 2026-12-05 is held by
# the code on its own and cannot be released here: only a new audit replaces it.
# Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-hold}"
case "$ID" in ''|*[!0-9]*) echo "Usage: bash scripts/seo_audit_hold.sh CLIENT_ID [release]"; exit 1 ;; esac
case "$MODE" in hold|release) ;; *) echo "Usage: bash scripts/seo_audit_hold.sh CLIENT_ID [release]"; exit 1 ;; esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/seo-audit/hold/$ID"
[ "$MODE" = "release" ] && URL="$URL?release=true"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing changed."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d.get("has_audit"):
    print("No stored audit for this client (or no readable answer).")
else:
    print(f"Stored audit built {d.get('built_at_israel')} (Israel time): " + (f"HELD ({d.get('reason')})" if d.get("held") else "not held"))
PY
rm -f "$OUT"
