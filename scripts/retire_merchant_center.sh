#!/usr/bin/env bash
# One-time Merchant Center cleanup (run in Cloud Shell from the repo root).
# Calls POST /api/admin/merchant-center/retire, which revokes every stored
# Merchant Center grant at Google and deletes the rows. Safe to re-run.
# Prints only the HTTP status and counts - never the admin key.
set -u

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/merchant-center/retire"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -X POST "$URL" -H "X-Admin-Key: $AK")
unset AK

echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1]))["data"]
    rows = list(data["clients"].values())
    removed = sum(1 for r in rows if r.get("removed"))
    errors = sum(1 for r in rows if "error" in r)
    print(f"clients: {data['count']}  removed: {removed}  errors: {errors}")
except Exception:
    print("No counts in the response (see the HTTP status above).")
PY
rm -f "$OUT"
