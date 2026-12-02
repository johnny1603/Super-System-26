#!/usr/bin/env bash
# The owner starts (or re-reads) ONE client's SEO audit (core/seo_audit, docs/SEO-AUDIT.md).
# The ONLY input is the client id: the site, the phrases and the competitors are derived by the system.
#   bash scripts/seo_audit_run.sh CLIENT_ID          # run it now (spends from the paid data balance, behind the daily ceiling)
#   bash scripts/seo_audit_run.sh CLIENT_ID stored   # print what is stored, spend nothing
# Never prints the admin key. Run in Cloud Shell.
set -u

CLIENT_ID="${1:-}"
MODE="${2:-run}"
case "$CLIENT_ID" in
  *[!0-9]*|"") echo "Usage: bash scripts/seo_audit_run.sh CLIENT_ID [stored]"; exit 1 ;;
esac
case "$MODE" in
  run|stored) ;;
  *) echo "Usage: bash scripts/seo_audit_run.sh CLIENT_ID [stored]"; exit 1 ;;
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
if [ "$MODE" = "run" ]; then
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" --max-time 295 -X POST -H "X-Admin-Key: $AK" "$BASE/run/${CLIENT_ID}")
else
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/${CLIENT_ID}")
fi
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    body = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("No JSON in the response (see the HTTP status above).")
    sys.exit()
data = body.get("data")
if not data:
    print(f"did not run / nothing stored: {body.get('detail')}")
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
run = data.get("run") or {}
if run:
    p, g = run.get("phrases") or {}, run.get("pages") or {}
    print(f"\n[owner only] run time: {run.get('seconds')} s of a {run.get('time_budget_seconds')} s budget, positions read {run.get('read_depth')} deep")
    print(f"[owner only] phrases: {p.get('checked')} of {p.get('total')} checked, {p.get('not_checked_in_this_run')} not checked in this run, {p.get('other')} other (not sent / refused / unreadable)")
    print(f"[owner only] pages: {g.get('checked')} of {g.get('total')} crawled, {g.get('not_checked_in_this_run')} not checked in this run, {g.get('other')} other")
strategy = ((data.get("stored") or {}).get("latest") or {}).get("strategy") or {}
if strategy.get("internal"):
    print(f"\n[owner only] internal estimate: {strategy['internal'].get('months')} months; the client reads {strategy.get('committed_months')}")
PY
rm -f "$OUT"
