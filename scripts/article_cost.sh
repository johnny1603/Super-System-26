#!/usr/bin/env bash
# READ ONLY: what ONE site article really cost us to produce, from the metered cost rows of the article path.
#   bash scripts/article_cost.sh
# It writes no article and spends nothing. With no metered article yet it says so and gives no number.
# Never prints the admin key. Run in Cloud Shell.
set -u

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/article-cost"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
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
draft, revision = d.get("draft") or {}, d.get("revision") or {}
print("What a draft is: " + str(d.get("what_a_draft_is")))
if not draft.get("runs"):
    print("\nNO METERED ARTICLE YET: no article draft has been written since costs were labelled, so there is no number.")
    print("For a measured one: ask for an article in the website specialist's chat of an internal account, then run this again.")
    sys.exit()
rate = draft.get("usd_to_ils")
print(f"\nDRAFTS metered: {draft['runs']}")
print(f"  one draft: median ${draft['median_usd']} (about {draft['median_ils']} ILS), mean ${draft['mean_usd']}, "
      f"least ${draft['min_usd']}, most ${draft['max_usd']}   [1 USD = {rate} ILS, our fixed rate]")
if revision.get("runs"):
    print(f"REVISIONS metered: {revision['runs']}; one revision: median ${revision['median_usd']} (about {revision['median_ils']} ILS), most ${revision['max_usd']}")
else:
    print("REVISIONS metered: none yet.")
weekly = round(draft["median_ils"] * 52 / 12, 2)
worst = round(draft["max_ils"] * 52 / 12, 2)
print(f"\nOne article a week = 52/12 articles a month: about {weekly} ILS a month at the median, {worst} ILS at the most expensive draft seen.")
print("Against the 500 ILS organic package, a 50% margin leaves 250 ILS a month for ALL of its costs.")
print("Not included above: " + str(d.get("not_included")))
print("\nThe latest drafts:")
for r in (draft.get("latest") or [])[:10]:
    print(f"  {r.get('at')}  client {r.get('client_id')}  ${r.get('usd')}  ({r.get('calls')} metered calls: {', '.join(r.get('categories') or [])})")
PY
rm -f "$OUT"
