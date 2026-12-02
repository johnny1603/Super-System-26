#!/usr/bin/env bash
# The owner starts (or re-reads) ONE client's SEO audit (core/seo_audit, docs/SEO-AUDIT.md).
# The ONLY input is the client id: the site, the phrases and the competitors are derived by the system.
#   bash scripts/seo_audit_run.sh CLIENT_ID          # SEND it now (spends from the paid data balance, behind the daily ceiling),
#                                                    #   then look once a minute for up to 30 minutes until it is finished
#   bash scripts/seo_audit_run.sh CLIENT_ID collect  # one more look at an audit in flight (free); finishes it when everything is in
#   bash scripts/seo_audit_run.sh CLIENT_ID stored   # print what is stored, spend nothing
# The audit runs in TWO STAGES: the position reads are posted to the vendor's queue, and the scheduler job
# seo-audit-collect (every 5 minutes) collects and finishes it even if this script is closed. Until it is
# finished the client sees nothing new: the previous report, or no report at all.
# Never prints the admin key. Run in Cloud Shell.
set -u

CLIENT_ID="${1:-}"
MODE="${2:-run}"
case "$CLIENT_ID" in
  *[!0-9]*|"") echo "Usage: bash scripts/seo_audit_run.sh CLIENT_ID [collect|stored]"; exit 1 ;;
esac
case "$MODE" in
  run|stored|collect) ;;
  *) echo "Usage: bash scripts/seo_audit_run.sh CLIENT_ID [collect|stored]"; exit 1 ;;
esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
BASE="https://app.uallak.com/api/admin/seo-audit"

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
PRN=$(mktemp)
cat > "$PRN" <<'PY'
import json, sys
try:
    body = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("No JSON in the response (see the HTTP status above).")
    sys.exit()
data = body.get("data")
if not data:
    print(f"not sent / nothing stored: {body.get('detail')}")
    sys.exit()
run = data.get("run") or {}
if data.get("state") == "none":
    print("no audit is in flight for this client")
    sys.exit()
if data.get("state") == "waiting":
    p = run.get("phrases") or {}
    print(f"[owner only] IN FLIGHT: sent {run.get('sent_at')}, {run.get('minutes_in_flight')} min ago; closes by itself {run.get('bound_minutes')} min after sending")
    print(f"[owner only] position reads: {p.get('collected')} of {p.get('total')} collected, {p.get('waiting')} waiting, {p.get('not_queued')} not queued (not sent / refused)")
    print(f"[owner only] paid at posting so far: ${run.get('queue_cost_usd')}   the vendor's last words: {run.get('vendor_last_said')}")
    sys.exit()
view = data.get("view") or {}
print(view.get("title"))
print(view.get("by"))
print(view.get("summary"))
for section in view.get("sections") or []:
    print("\n== " + str(section.get("title")))
    for line in section.get("lines") or []:
        print("  " + line)
    for block in section.get("blocks") or []:
        print("  [" + block["title"] + "]")
        for item in block["items"]:
            print("    " + item)
    for row in section.get("rows") or []:
        print("  | " + " | ".join(str(c) for c in row["cells"]))
    for note in section.get("notes") or []:
        print("  (" + note + ")")
if run:
    p, g, q = run.get("phrases") or {}, run.get("pages") or {}, run.get("queue") or {}
    print(f"\n[owner only] our working time in both stages: {run.get('seconds')} s (finishing stage budget {run.get('finish_time_budget_seconds')} s), positions read {run.get('read_depth')} deep")
    print(f"[owner only] send to finish: {q.get('waited_minutes')} min (bound {q.get('bound_minutes')} min); closed by the bound: {q.get('closed_by_bound')} phrases")
    print(f"[owner only] queued reads seen back: {q.get('reads_returned')}; the first {q.get('first_returned_minutes')} min after sending, the LAST {q.get('last_returned_minutes')} min after sending (upper bounds: seen at the look that found them)")
    print(f"[owner only] phrases: {p.get('checked')} of {p.get('total')} checked, {p.get('not_checked_in_this_run')} not checked in this run, {p.get('other')} other (not sent / refused / unreadable)")
    print(f"[owner only] pages: {g.get('checked')} of {g.get('total')} crawled, {g.get('not_checked_in_this_run')} not checked in this run, {g.get('other')} other")
if data.get("in_flight"):
    print(f"[owner only] a NEW audit is in flight (sent {data['in_flight'].get('sent_at')}); the report above is the previous one, as the client sees it")
strategy = ((data.get("stored") or {}).get("latest") or {}).get("strategy") or {}
if strategy.get("internal"):
    print(f"\n[owner only] internal estimate: {strategy['internal'].get('months')} months; the client reads {strategy.get('committed_months')}")
PY

state_of() {
  python3 - "$OUT" <<'PY'
import json, sys
try:
    print((json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}).get("state") or "none")
except Exception:
    print("none")
PY
}

if [ "$MODE" = "stored" ]; then
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/${CLIENT_ID}")
elif [ "$MODE" = "collect" ]; then
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" --max-time 295 -X POST -H "X-Admin-Key: $AK" "$BASE/collect/${CLIENT_ID}")
else
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" --max-time 295 -X POST -H "X-Admin-Key: $AK" "$BASE/run/${CLIENT_ID}")
  if [ "$(state_of)" = "waiting" ]; then
    echo "HTTP $STATUS"
    python3 "$PRN" "$OUT"
    echo "Looking once a minute (free) for up to 30 minutes. Ctrl-C stops the looking, not the audit: the scheduler finishes it."
    for _ in $(seq 1 30); do
      sleep 60
      STATUS=$(curl -s -o "$OUT" -w "%{http_code}" --max-time 295 -X POST -H "X-Admin-Key: $AK" "$BASE/collect/${CLIENT_ID}")
      if [ "$(state_of)" != "waiting" ]; then break; fi
      printf "."
    done
    echo
  fi
fi
unset AK
echo "HTTP $STATUS"
python3 "$PRN" "$OUT"
rm -f "$OUT" "$PRN"
