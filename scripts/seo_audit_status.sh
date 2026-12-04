#!/usr/bin/env bash
# READ ONLY: where ONE client's SEO audit stands (core/seo_audit.flight_status, docs/SEO-AUDIT.md).
#   bash scripts/seo_audit_status.sh CLIENT_ID
# It NEVER sends, never charges and never finishes an audit: it reads what is stored. For an audit in flight the
# counts are as of the scheduler's last look (every 5 minutes). To SEND a new paid audit: scripts/seo_audit_run.sh.
# Never prints the admin key. Run in Cloud Shell.
set -u

CLIENT_ID="${1:-}"
case "$CLIENT_ID" in
  *[!0-9]*|"") echo "Usage: bash scripts/seo_audit_status.sh CLIENT_ID"; exit 1 ;;
esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/seo-audit/status/${CLIENT_ID}"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
unset AK
echo "HTTP $STATUS  (a read: nothing was sent and nothing was charged)"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above).")
    sys.exit()
state = d.get("state")
if state == "none":
    print("NO AUDIT: nothing in flight and nothing stored for this client.")
    sys.exit()
r = d.get("position_reads") or {}
cost = d.get("posted_cost_usd")
if state == "in_flight":
    print(f"IN FLIGHT. Sent {d.get('sent_at_israel') or d.get('sent_at')} (Israel time), {d.get('minutes_in_flight')} min ago; "
          f"it closes by itself {d.get('bound_minutes')} min after sending.")
    print(f"As of the scheduler's last look: {d.get('last_look_at_israel') or d.get('last_look_at') or 'not looked at yet'}")
    print(f"Position reads: {r.get('collected')} collected / {r.get('waiting')} waiting / {r.get('refused')} refused "
          f"/ {r.get('not_sent')} not sent (our ceiling) / {r.get('other')} other, of {r.get('total')}")
else:
    print(f"CLOSED. Sent {d.get('sent_at_israel') or d.get('sent_at')}, closed {d.get('closed_at_israel') or d.get('closed_at')} (Israel time).")
    print(f"Run time: {d.get('run_minutes')} minutes")
    print(f"Position reads: {r.get('collected')} collected / {r.get('refused')} refused / {r.get('not_sent')} not sent (our ceiling) "
          f"/ {r.get('closed_by_bound')} closed by the bound, of {r.get('total')}")
crawl = d.get("site_crawl") or {}
print(f"Site crawl: {json.dumps(crawl, ensure_ascii=False)}")
if cost:
    print(f"Charged at posting (the vendor's own cost field): position reads ${cost.get('position_reads')}, "
          f"site crawl {('$' + str(cost.get('site_crawl'))) if cost.get('site_crawl') else 'no cost in the answer (billed per page as it crawls)'}")
else:
    print("Charged at posting: not kept for this run (it was sent before this was recorded).")
spent = d.get("spent_today")
if spent and spent.get("usd") is not None:
    print(f"This client's metered spend on the paid data source today ({spent.get('day_utc')} UTC): ${spent.get('usd')} of ${spent.get('cap_usd')}")
else:
    print("Today's metered spend: could not be read.")
phrases = d.get("phrases") or []
print(f"\nThe {len(phrases)} phrases of this audit and where each came from")
print("(agreed = agreed with / given by the client; found = the client's own site already appears for it; derived = written from the client's file):")
for p in phrases:
    print(f"  [{p.get('origin')}] {p.get('phrase')}")
if d.get("next"):
    print("\n" + d["next"])
PY
rm -f "$OUT"
