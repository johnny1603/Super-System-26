#!/usr/bin/env bash
# The owner's step-by-step check of the paid SEO-data connector (docs/DATAFORSEO.md).
# Run in Cloud Shell, in this order:
#   bash scripts/dataforseo_probe.sh free                         # unbilled: Israel/Hebrew coverage + balance
#   bash scripts/dataforseo_probe.sh sandbox "KEYWORD" DOMAIN     # free, dummy data: proves the plumbing
#   bash scripts/dataforseo_probe.sh live "KEYWORD" DOMAIN        # REAL MONEY: one call per endpoint
#   bash scripts/dataforseo_probe.sh queue "KEYWORD"              # REAL MONEY: ONE task on the vendor's queue, 100 results deep,
#                                                                 #   then a free look every 20 s until it is ready (up to 50 minutes):
#                                                                 #   prints the price at posting and the measured wait
#   bash scripts/dataforseo_probe.sh collect                      # one more free look at that task (after a queue run that gave up waiting)
#   bash scripts/dataforseo_probe.sh report                       # everything stored + the audit estimate
# KEYWORD = one Hebrew search phrase, DOMAIN = a site without https:// (e.g. example.co.il).
# Never prints the admin key or the vendor login. Switches nothing on for any client.
set -u

MODE="${1:-}"
KEYWORD="${2:-}"
DOMAIN="${3:-}"
case "$MODE" in
  free|report|collect) ;;
  queue)
    if [ -z "$KEYWORD" ]; then
      echo "Usage: bash scripts/dataforseo_probe.sh queue \"KEYWORD\""
      exit 1
    fi ;;
  sandbox|live)
    if [ -z "$KEYWORD" ] || [ -z "$DOMAIN" ]; then
      echo "Usage: bash scripts/dataforseo_probe.sh $MODE \"KEYWORD\" DOMAIN"
      exit 1
    fi ;;
  *) echo "Usage: bash scripts/dataforseo_probe.sh free|sandbox|live|queue|collect|report [\"KEYWORD\" DOMAIN]"; exit 1 ;;
esac

CONFIRM=""
if [ "$MODE" = "queue" ]; then
  echo "This posts ONE paid task (search results, 100 deep) to the vendor's queue. Looking at it afterwards is free."
  read -rp "Type SPEND to continue: " CONFIRM
  if [ "$CONFIRM" != "SPEND" ]; then
    echo "Nothing was sent."
    exit 1
  fi
fi
if [ "$MODE" = "live" ]; then
  echo "This makes FOUR paid calls (search results, page crawl, ranked phrases, backlinks) from the vendor balance."
  read -rp "Type SPEND to continue: " CONFIRM
  if [ "$CONFIRM" != "SPEND" ]; then
    echo "Nothing was sent."
    exit 1
  fi
fi

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
BASE="https://app.uallak.com/api/admin/dataforseo"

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
BODY=$(mktemp)
PRN=$(mktemp)
cat > "$PRN" <<'PY'
import json, sys
try:
    body = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    print("No JSON in the response (see the HTTP status above).")
    sys.exit()
data = body.get("data")
if data is None:
    print(f"error: {body.get('detail')}")
    sys.exit()


def step(name, r):
    head = f"[{name}] {r.get('mode')} at {r.get('at')}: {r.get('outcome')}"
    print(head)
    if r.get("outcome") == "refused":
        print(f"    the vendor's own words: {r.get('vendor_code')} — {r.get('vendor_said')} (HTTP {r.get('http')})")
    elif r.get("outcome") == "not_sent":
        print(f"    OUR OWN ceiling stopped it, nothing went out: {r.get('detail')}")
    elif not r.get("ok"):
        print(f"    {r.get('detail')}")
    if "hebrew" in r:
        h = r.get("hebrew")
        print(f"    Israel in the list: {r.get('israel_found')}   Hebrew: "
              + (f"{h.get('keywords')} keywords, {h.get('serps')} results pages" if h else "NOT LISTED"))
        for lang in r.get("languages") or []:
            print(f"      {lang.get('code')}: {lang.get('keywords')} keywords, {lang.get('serps')} results pages")
    if "balance" in r:
        print(f"    balance: ${r.get('balance')}   total deposited: ${r.get('total')}")
    if "cost_usd" in r:
        print(f"    cost by the response's own field: ${r.get('cost_usd')}"
              + ("   (sandbox: dummy data, nothing charged)" if r.get("dummy_data") else "") + f"   rows: {r.get('items')}")
        if r.get("seconds") is not None:
            print(f"    time: {r.get('seconds')} s for the call" + (f"   asked: depth {r['asked']['depth']}" if (r.get("asked") or {}).get("depth") else ""))
        if r.get("rows_without_address") is not None:
            print(f"    rows that came back without their real address (Google's redirect link): {r.get('rows_without_address')}")
        print("    " + json.dumps(r.get("sample"), ensure_ascii=False)[:900])
    if "task_id" in r and "ready" not in r:
        print(f"    posted to the queue at {r.get('posted_at')}: depth {(r.get('asked') or {}).get('depth')}, {(r.get('asked') or {}).get('priority')} priority")
        print(f"    price at posting, by the response's own field: ${r.get('cost_usd')}")
    if "ready" in r:
        if r.get("ready"):
            print(f"    READY. Seen ready {r.get('seconds_since_post')} s after posting (an upper bound: the looks are 20 s apart)")
            print(f"    rows: {r.get('items')}   rows without their real address: {r.get('rows_without_address')}   price at posting: ${r.get('cost_usd_at_posting')}")
            print("    " + json.dumps(r.get("sample"), ensure_ascii=False)[:900])
        else:
            print(f"    not ready {r.get('seconds_since_post')} s after posting. The vendor's own words: {r.get('vendor_code')} — {r.get('vendor_said')}")


if sys.argv[2] != "report":
    for name, r in data.items():
        step(name, r)
    sys.exit()
c, b = data.get("connector") or {}, data.get("budget") or {}
print(f"client work switch: {'ON' if c.get('enabled') else 'OFF'} (setting {c.get('setting_on')}, login present {c.get('login_present')})")
print(f"today {b.get('day')}: ${b.get('used_usd')} used of ${b.get('global_per_day_usd')} (per client ${b.get('per_client_per_day_usd')}), "
      f"{b.get('calls')} paid calls; ledger readable: {b.get('known')}")
print(f"last balance read: {b.get('balance')}   alert line: ${b.get('balance_alert_usd')}")
print(f"Hebrew volumes: {data.get('hebrew_volumes')}")
for name, r in sorted((data.get("steps") or {}).items()):
    step(name, r)
e = data.get("audit_estimate") or {}
if e.get("measured"):
    print(f"FULL AUDIT, one client, at measured prices: ${e.get('total_usd')}")
    for line in e.get("lines") or []:
        print(f"    {line['endpoint']}: {line['calls']} calls x ${line['measured_cost_per_call_usd']} = ${line['usd']}")
else:
    print(f"FULL AUDIT estimate: NOT MEASURED YET — no successful live call for: {', '.join(e.get('missing') or [])}")
print(f"    basis: {e.get('basis')}")
PY

send() {   # send MODE -> the response in $OUT, the HTTP status in $STATUS
  python3 - "$1" "$KEYWORD" "$DOMAIN" "$CONFIRM" > "$BODY" <<'PY'
import json, sys
print(json.dumps({"mode": sys.argv[1], "keyword": sys.argv[2], "domain": sys.argv[3], "confirm": sys.argv[4]}))
PY
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" --max-time 280 -H "X-Admin-Key: $AK" \
    -H "Content-Type: application/json" --data-binary "@$BODY" "$BASE/probe")
}

look_state() {   # READY / WAIT / STOP from the last collect answer
  python3 - "$OUT" <<'PY'
import json, sys
try:
    r = (json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}).get("queue_collect") or {}
except Exception:
    r = {}
print("READY" if r.get("ready") else "WAIT" if r.get("ok") else "STOP")
PY
}

if [ "$MODE" = "report" ]; then
  STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/report")
elif [ "$MODE" = "queue" ]; then
  send queue
  echo "HTTP $STATUS"
  python3 "$PRN" "$OUT" queue
  POSTED=$(python3 - "$OUT" <<'PY'
import json, sys
try:
    print("yes" if ((json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}).get("queue_post") or {}).get("ok") else "no")
except Exception:
    print("no")
PY
)
  if [ "$POSTED" != "yes" ]; then
    unset AK
    rm -f "$OUT" "$BODY" "$PRN"
    exit 1
  fi
  echo "Looking every 20 s (free) until it is ready, for up to 50 minutes. Ctrl-C stops the looking, not the task."
  STATE="WAIT"
  for _ in $(seq 1 150); do
    sleep 20
    send collect
    STATE=$(look_state)
    if [ "$STATE" != "WAIT" ]; then break; fi
    printf "."
  done
  echo
  if [ "$STATE" = "WAIT" ]; then
    echo "Still not ready after 50 minutes. Look again later: bash scripts/dataforseo_probe.sh collect"
  fi
  MODE="collect"
else
  send "$MODE"
fi
unset AK
echo "HTTP $STATUS"
python3 "$PRN" "$OUT" "$MODE"
rm -f "$OUT" "$BODY" "$PRN"
