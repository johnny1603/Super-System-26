#!/usr/bin/env bash
# READ ONLY: who asked whom for what (core/work_requests, docs/WORK-REQUESTS.md).
#   bash scripts/work_requests.sh            # everyone, newest first
#   bash scripts/work_requests.sh 27         # one client
#   bash scripts/work_requests.sh team       # what each agent does for the others
# Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

ARG="${1:-}"
QUERY="limit=100"
case "$ARG" in
  ""|team) ;;
  *[!0-9]*) echo "A client id is a number."; unset AK; exit 1 ;;
  *) QUERY="client_id=$ARG&limit=100" ;;
esac

OUT=$(mktemp)
STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/work-requests?$QUERY")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" "$ARG" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above). HTTP 404 = this version is not deployed yet.")
    sys.exit()
if sys.argv[2] == "team":
    for agent, spec in (d.get("team") or {}).items():
        print(f"\n{agent}: {spec.get('domain')}")
        for kind, what in (spec.get("does") or {}).items():
            print(f"   {kind}: {what}")
        if not spec.get("does"):
            print("   (does nothing on request)")
    sys.exit()
rows = d.get("requests") or []
if not rows:
    print("No requests on record.")
for r in rows:
    line = f"{str(r.get('at') or '')[:16]}  {r.get('requester')} -> {r.get('receiver')}  {r.get('kind')}  client {r.get('client_id') or '-'}  {str(r.get('status')).upper()}"
    if r.get("refusal"):
        line += f" ({r['refusal']})"
    print(line)
    if r.get("why"):
        print("    why:", r["why"])
    package = r.get("package") or {}
    if package.get("estimate") is not None or package.get("basis"):
        print(f"    package: estimate {package.get('estimate')} / left {package.get('left')} ({package.get('basis')})")
    for key in ("result", "error", "detail"):
        if r.get(key):
            print(f"    {key}:", json.dumps(r[key], ensure_ascii=False)[:400])
PY
rm -f "$OUT"
