#!/usr/bin/env bash
# OWNER PREVIEW, READ ONLY: the data of the organic report in the approved design for ONE client (core/organic_report).
#   bash scripts/organic_report_preview.sh 27          # the sections, what is hidden and why, what the system cannot do
#   bash scripts/organic_report_preview.sh 27 json     # the whole answer as JSON
#   bash scripts/organic_report_preview.sh 27 page     # THE DESIGNED PAGE, saved as ~/organic-report-27.html
#   bash scripts/organic_report_preview.sh 27 page held  # the same from an audit that is HELD (owner only)
# In a browser signed in to /admin: https://app.uallak.com/api/admin/organic-report/27/preview?held=1&forecast=1
# Reads stored rows only: no vendor call, no model call, nothing written, no client is told. The existing report is
# not touched. Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-show}"
case "$ID" in ''|*[!0-9]*) echo "Usage: bash scripts/organic_report_preview.sh CLIENT_ID [json]"; exit 1 ;; esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/organic-report/$ID"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
trap 'rm -f "$OUT"; unset AK' EXIT
if [ "$MODE" = "page" ]; then
  HELD=0; [ "${3:-}" = "held" ] && HELD=1
  FILE="$HOME/organic-report-$ID.html"
  STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL/page?held=$HELD&forecast=1")
  echo "HTTP $STATUS  (a read: nothing was sent and nothing was charged)"
  if [ "$STATUS" = "200" ]; then
    cp "$OUT" "$FILE"
    echo "The designed page (forecast drawn for you, whatever the client's setting): $FILE"
    echo "To see it: cloudshell download $FILE   - then open the file in a browser."
  else
    echo "NOTHING IS SHOWN:"; head -c 400 "$OUT"; echo
    [ "$HELD" = "0" ] && echo "If the audit is held: bash scripts/organic_report_preview.sh $ID page held"
  fi
  exit 0
fi
STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
echo "HTTP $STATUS  (a read: nothing was sent and nothing was charged)"
python3 - "$OUT" "$MODE" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if sys.argv[2] == "json":
    print(json.dumps(d, ensure_ascii=False, indent=1))
    sys.exit()
if not d.get("available"):
    print(f"NOTHING IS SHOWN: {d.get('reason') or 'no readable answer'}")
    sys.exit()
page, owner = d.get("page") or {}, d.get("owner") or {}
h = page.get("header") or {}
print(f"\n{h.get('client_name')}  {h.get('domain')}   measured {h.get('at_israel')} (Israel time)   research: {owner.get('research')}")
print(f"\n== HEADLINE (measured only): {page.get('headline')}")
print(f"== WHAT URI'S OPENING STANDS ON: {page.get('opening')}")
fc = owner.get("forecast") or {}
print(f"== FORECAST (shown to the client: {owner.get('forecast_shown_to_client')}; client setting organic_report_forecast)")
for hz in fc.get("horizons") or []:
    print(f"   {hz['horizon']:11} {hz['topics']} topic(s), {hz['monthly_searches']} searches a month -> {hz['conservative']} / {hz['likely']} / {hz['optimistic']} visits a month (position 3 / 2 / 1)")
if fc:
    print(f"   source: {fc['source']['name']}, {fc['source']['period']}, {fc['source']['measure']}; Israeli sample: {fc['source']['israeli_sample']}")
    print(f"   our assumption: {fc['assumption']}")
words = {"decided": "position {position} (decided by agreeing reads)", "approximate": "about {position} (ONE deep read - approximate)",
         "not_found": "not in the first {depth} (decided)", "next_report": "no position - measured in the next report"}
print("\n== PART A: WHERE THE CLIENT STANDS")
for r in (page.get("standing") or {}).get("rows") or []:
    p = r["position"]
    notes = f"   + also in: {', '.join(p['notes'])}" if p.get("notes") else ""
    action = f"   action: {r['action']['kind']} [{r['action']['who']}]" if r.get("action") else ""
    print(f"{r['monthly_searches']:>8}  {r['topic']}   {words[p['kind']].format(**p)}{notes}{action}")
    if r.get("variants"):
        print(f"          merged: {' | '.join(r['variants'])}")
a = page.get("above") or {}
print("\n== WHO RANKS ABOVE (comparable sites only)")
for r in a.get("rows") or []:
    print(f"   {r['domain']:35} phrases {r.get('phrases')}/{r.get('of')}   links {r.get('links', '-')}   linking sites {r.get('linking_sites', '-')}")
if a.get("platforms"):
    print(f"   platforms and marketplaces (never competitors): {', '.join(a['platforms'])}")
s = page.get("site") or {}
print(f"\n== THE SITE ITSELF   score: {(s.get('score') or {}).get('out_of_10', 'hidden')}")
if s.get("two_hosts"):
    print(f"   FIRST ISSUE: the site also answers under {', '.join(s['two_hosts']['other_hosts'])}" + ("  (it stands ABOVE the main domain)" if s["two_hosts"].get("outranks_main") else ""))
for r in s.get("rows") or []:
    print(f"   {r['key']:16} {({True: 'ok', False: 'ISSUE'}.get(r.get('ok'), ''))} { {k: v for k, v in r.items() if k not in ('key', 'ok', 'source', 'at')} }")
print("\n== PART B")
for c in (page.get("audiences") or {}).get("cards") or []:
    print(f"   AUDIENCE [{c['status']}] {c['who']}: {c['monthly_searches']} searches a month; {' | '.join(c['leading_phrases'])}; peak months {c.get('peak_months', '-')}")
m = page.get("market") or {}
if m:
    print(f"   MARKET: {m['total_monthly_searches']} searches a month; last three months {m.get('last_three_months', '-')}; "
          f"seasonality {m.get('seasonality', 'not said')}; paid click {m.get('paid_click', 'not stored')}")
print(f"   PROSPECTS: {len((page.get('prospects') or {}).get('rows') or [])} site(s)")
for st in (page.get("stages") or {}).get("steps") or []:
    print(f"   {st.get('order'):>2}. weeks {st.get('weeks')} [{st.get('section')}] {st.get('what')}   -> {st['who']}")
print(f"   STOP RULE: {page.get('stop_rule')}")
print(f"   NOT CONNECTED: {page.get('not_connected', [])}")
print("\n== HIDDEN FROM THE CLIENT, AND WHY")
for key, why in (owner.get("hidden") or {}).items():
    print(f"   {key}: {why}")
print("\n== TASKS THE SYSTEM CANNOT EXECUTE ON THIS SITE (never shown as ours)")
for st in owner.get("cannot_execute") or []:
    print(f"   weeks {st.get('weeks')} [{st.get('action')}] {st.get('what')}")
if not owner.get("cannot_execute"):
    print("   none in the stored plan")
PY
