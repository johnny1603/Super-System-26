#!/usr/bin/env bash
# Google reviews, the SEARCH only (core/google_reviews.trace): is an empty result our request, or Google's answer?
# Prints the exact body we send to places:searchText and the exact answer, four ways:
#   1. as sent today (ids only)                2. the same body, asking for names and addresses too
#   3. without regionCode and languageCode     4. with businesses that show no address (service-area businesses)
#
#   bash scripts/reviews_trace.sh                    # client 27, the business name on file
#   bash scripts/reviews_trace.sh 27 "name city"     # these words instead
#
# Reads only. Nothing is stored (not even the place id) and nothing reaches the client. The list price of each
# request is printed beside it. Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

CLIENT="${1:-27}"
QUERY="${2:-}"
BODY=$(python3 -c 'import json,sys; print(json.dumps({"client_id": int(sys.argv[1]), "query": sys.argv[2]}))' "$CLIENT" "$QUERY" 2>/dev/null)
if [ -z "$BODY" ]; then echo "The client id could not be read. Nothing sent."; unset AK; exit 1; fi

OUT=$(mktemp)
STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" --data "$BODY" "$BASE/api/admin/reviews/trace")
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
if not d.get("available"):
    print("NOT RUN. Why:", d.get("why"), d.get("detail") or "")
    sys.exit()
print("Searched for:", d.get("searched_for"))
print("Site on file:", d.get("site_on_file") or "(none)")
print("We send regionCode =", (d.get("we_send") or {}).get("regionCode"), "and languageCode =", (d.get("we_send") or {}).get("languageCode"))
counts = {}
for n, r in enumerate(d.get("runs") or [], 1):
    print()
    print("=" * 78)
    print(f"{n}. {r.get('variant')}")
    if r.get("error"):
        print("   NOT SENT / FAILED:", r["error"])
        print("   body:", json.dumps(r.get("body"), ensure_ascii=False))
        continue
    print("   POST", r.get("url"))
    print("   X-Goog-FieldMask:", r.get("field_mask"), "  (the key header is sent and never shown)")
    print("   list price of this request (USD):", r.get("list_price_usd"), " tier:", r.get("sku"))
    print("   REQUEST BODY:")
    print("   " + json.dumps(r.get("body"), ensure_ascii=False))
    print("   HTTP", r.get("http_status"))
    print("   RAW RESPONSE:")
    raw = r.get("raw_response") or ""
    print("   " + (raw if raw.strip() else "(empty)").replace("\n", "\n   "))
    try:
        places = (json.loads(raw) or {}).get("places") or []
    except Exception:
        places = None
    counts[r.get("variant")] = None if places is None else len(places)
print()
print("=" * 78)
print("PLACES RETURNED, by variant:")
for name, count in counts.items():
    print(f"   {name}: {'could not be read' if count is None else count}")
base = counts.get("as_sent_today_with_names")
if base == 0:
    wide = counts.get("with_businesses_that_show_no_address")
    bare = counts.get("without_region_and_language")
    if wide:
        print("=> Found ONLY when businesses that show no address are included: the profile is a service-area business.")
    elif bare:
        print("=> Found ONLY without the region and the language.")
    elif wide == 0 and bare == 0:
        print("=> Nothing came back any of the four ways for these words.")
print("(Google Maps. Shown here for the check only, not stored.)")
PY
rm -f "$OUT"
