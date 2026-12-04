#!/usr/bin/env bash
# The server time of every data request a client page makes (core/request_timing, docs/PAGE-SPEED.md).
#   bash scripts/page_speed_report.sh          # print the table
#   bash scripts/page_speed_report.sh reset    # empty the table before a measured run
# A measured run: reset, open each client page 5 times in the browser (reload between), then print.
# For the after-idle figure: leave the service without a request for 20 minutes, open the page ONCE, print.
# The table is the memory of the ONE instance that answers; it holds durations and route names only.
# Never prints the admin key. Run in Cloud Shell.
set -u

MODE="${1:-show}"
case "$MODE" in
  show|reset) ;;
  *) echo "Usage: bash scripts/page_speed_report.sh [reset]"; exit 1 ;;
esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/request-timing"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
if [ "$MODE" = "reset" ]; then
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL/reset")
  unset AK
  echo "HTTP $STATUS - the timing table of the instance that answered is empty now."
  rm -f "$OUT"
  exit 0
fi
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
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
print(f"Instance {d.get('instance')} (started {d.get('instance_started_at')} UTC), {d.get('requests_seen')} requests seen.")
print("ONE instance's memory: if the service ran several instances, this is the one that answered.")
target = d.get("target_request_ms")
print(f"\nServer time per data request, ms. Warm = not after idle. Target: no request above {target} ms.\n")
print(f"{'request':58} {'n':>4} {'median':>8} {'worst':>8}  after idle ({d.get('idle_seconds')} s without a request)")
for use in d.get("page_use") or []:
    page = use["page"]
    lines = (d.get("pages") or {}).get(page) or []
    print(f"\n== {page}  ({use['requests']} requests)")
    for l in lines:
        w = l["warm"]
        mark = "  OVER" if l.get("over_target") else ""
        idle = ", ".join(str(x) for x in l.get("after_idle_ms") or []) or "-"
        med = "-" if w["median_ms"] is None else w["median_ms"]
        worst = "-" if w["worst_ms"] is None else w["worst_ms"]
        print(f"{l['route'][:58]:58} {w['n']:>4} {med:>8} {worst:>8}  {idle}{mark}")
loop = d.get("loop") or {}
print(f"\nEvent loop while a request was in flight: {loop.get('late')} of {loop.get('samples')} samples woke more than "
      f"{loop.get('noted_from_ms')} ms late; worst {loop.get('worst_ms')} ms at {loop.get('worst_at') or '-'}.")
print("A large figure = requests queued behind one blocking handler BEFORE their own time above was measured.")
PY
rm -f "$OUT"
