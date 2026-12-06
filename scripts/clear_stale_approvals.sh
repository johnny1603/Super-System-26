#!/usr/bin/env bash
# Close NOW every approval request that can no longer be completed, and print what was closed
# (core/operator_stale, docs/OPERATOR.md): one-time codes past their time, proposed changes nobody approved,
# pull requests nobody merged, deploys whose result was never read. Deletes no code and deploys nothing.
# The same sweep runs by itself every 30 minutes after this version is deployed.
#   bash scripts/clear_stale_approvals.sh
# Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/approvals/sweep")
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
print(f"codes removed: {d.get('codes')}   changes closed: {len(d.get('changes') or [])}   not closed: {len(d.get('not_closed') or [])}")
print(d.get("report") or "Nothing was waiting: no approval request is left open past its time.")
PY
rm -f "$OUT"
