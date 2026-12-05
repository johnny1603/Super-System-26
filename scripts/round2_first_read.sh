#!/usr/bin/env bash
# The first live read of ONE client's Search Console and Analytics connections (core/round2_first_read,
# docs/GOOGLE-ROUND2.md "First live connection").
#   bash scripts/round2_first_read.sh CLIENT_ID
# READS ONLY, through the client's own grants: the properties the login reaches, the Search Console queries for the
# client's approved phrases (Israel, 28 days), Organic Search sessions and key events from Analytics. It costs nothing
# and changes nothing. A call that failed is printed with Google's own answer, so it can be pasted back.
# Never prints the admin key or a token. Run in Cloud Shell.
set -u

CLIENT_ID="${1:-}"
case "$CLIENT_ID" in
  *[!0-9]*|"") echo "Usage: bash scripts/round2_first_read.sh CLIENT_ID"; exit 1 ;;
esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/round2/first-read/${CLIENT_ID}"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -m 170 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
unset AK
echo "HTTP $STATUS  (reads only: nothing was changed and nothing was charged)"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above).")
    sys.exit()
if d.get("error"):
    print("FAILED:", d["error"])
    sys.exit()

def show_error(label, e):
    print(f"  {label} FAILED: {e.get('error')} HTTP {e.get('http_status')} {e.get('google_reason')}")
    print(f"    Google said: {e.get('said')}")

def head(title, part):
    print(f"\n=== {title} ===")
    if part.get("failed"):
        show_error("the whole part", part["failed"])
        return False
    print(f"  flag on the service: {'ON' if part.get('flag_on') else 'OFF (nothing is read while it is off)'}")
    c = part.get("connection")
    print(f"  connection: {('status ' + str(c.get('status')) + ', chosen: ' + (c.get('chosen') or 'none yet')) if c else 'NOT CONNECTED'}")
    if c and (c.get("rows_for_this_platform") or 1) > 1:
        print(f"  NOTE: {c.get('rows_for_this_platform')} stored rows for this connection; the newest is the one used "
              f"(older ones: {', '.join(str(x) for x in c.get('older_rows') or [])})")
    return bool(part.get("flag_on") and c)

sc = d.get("search_console") or {}
if head("SEARCH CONSOLE", sc):
    if sc.get("properties_error"):
        show_error("listing the properties", sc["properties_error"])
    for p in sc.get("properties") or []:
        print(f"  property: {p.get('site_url')}  ({p.get('kind')}, {p.get('permission')})")
    t = sc.get("target_phrases") or {}
    print(f"  target phrases: {t.get('count')} from {t.get('source') or 'nowhere (no table rows and nothing approved by the client)'}")
    if sc.get("read_error"):
        show_error("the query read", sc["read_error"])
    r = sc.get("read")
    if isinstance(r, str):
        print(f"  {r}")
    elif r:
        print(f"  read: {r.get('property')}  {r.get('from')}..{r.get('to')}  country {r.get('country')}")
        print(f"  queries returned: {r.get('rows')}  (row limit {r.get('row_limit')}: {'HIT - the list was cut' if r.get('row_limit_hit') else 'not hit'})")
        print(f"  target phrases matched (exact text): {r.get('matched')} of {r.get('target_phrases')}")
        for phrase in r.get("no_match") or []:
            print(f"    no query with this text: {phrase}")
    for row in sc.get("rows") or []:
        if row.get("position") is not None:
            print(f"    {row.get('phrase')}: average position {row.get('position')}, {row.get('impressions')} impressions, {row.get('clicks')} clicks")

ga = d.get("analytics") or {}
if head("ANALYTICS", ga):
    if ga.get("properties_error"):
        show_error("listing the properties", ga["properties_error"])
    for p in ga.get("properties") or []:
        print(f"  property: {p.get('property')}  {p.get('name')}  ({p.get('account_name')})")
    if isinstance(ga.get("read"), str):
        print(f"  {ga['read']}")
    if ga.get("key_events_error"):
        show_error("listing the key events", ga["key_events_error"])
    elif "key_events" in ga:
        print(f"  key events configured in the property: {', '.join(ga['key_events']) if ga['key_events'] else 'NONE (the page says: not configured)'}")
    if ga.get("first_data_error"):
        show_error("the first-session read", ga["first_data_error"])
    elif "first_data_date" in ga:
        print(f"  first recorded session: {ga.get('first_data_date')}")
    if ga.get("organic_search_error"):
        show_error("the Organic Search read", ga["organic_search_error"])
    o = ga.get("organic_search")
    if o:
        print(f"  Organic Search (key events: {o.get('key_events')}):")
        for w in o.get("windows") or []:
            cur, prev = w.get("current") or {}, w.get("previous") or {}
            print(f"    last {w.get('days')} days: sessions {cur.get('sessions')} (previous {prev.get('sessions')}), "
                  f"key events {cur.get('key_events')} (previous {prev.get('key_events')})")
    page = ga.get("page_read")
    if page:
        print(f"  the page's own read: {'FAILED, reason ' + str(page.get('reason')) + ' (' + str(page.get('said')) + ')' if page.get('error') else 'ok, read at ' + str(page.get('pulled_at'))}")
        if page.get("sources"):
            print(f"  sessions by source, last 30 days: {json.dumps(page['sources'].get('sessions'), ensure_ascii=False)}")
print("\nNone = not measured / not configured, never zero.")
PY
rm -f "$OUT"
