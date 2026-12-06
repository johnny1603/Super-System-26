#!/usr/bin/env bash
# Google reviews (core/google_reviews): ONE live read of a client's place on Google Maps, to see what we can
# actually read before anything is built on it. Nothing is stored but the place id.
#
#   bash scripts/reviews_check.sh                 # client 27, searched by the business name on file
#   bash scripts/reviews_check.sh 27              # the same, another client id
#   bash scripts/reviews_check.sh 27 "name city"  # search for these words instead (the first result is taken as theirs)
#
# Costs one to three Place Details requests at list price (printed below). Never prints a key. Run in Cloud Shell.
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
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" --data "$BODY" "$BASE/api/admin/reviews/check")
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
r = d.get("result") or {}
print("Site on file:", d.get("site_on_file") or "(none)")
print("List price of one details request (USD):", d.get("list_price_per_details_request_usd"))
if not r.get("available"):
    print("NOT READ. Why:", r.get("why"), "|", r.get("searched_for") or "", r.get("detail") or "")
    if r.get("why") == "no_site_match":
        print("Places were found by name, but none names this site. Try: bash scripts/reviews_check.sh ID \"exact profile name and city\"")
    sys.exit()
print("Source:", r.get("source"), "| matched by:", r.get("matched_by"))
print("Place:", r.get("name"), "|", r.get("address"))
print("Kind:", r.get("kind"), "| status:", r.get("status"), "| opening hours listed:", r.get("has_opening_hours"))
print("Rating:", r.get("rating"), "from", r.get("ratings_count"), "ratings")
print("Reviews returned:", len(r.get("reviews") or []))
for one in r.get("reviews") or []:
    print("  -", one.get("stars"), "stars |", one.get("when"), "| language:", one.get("language"), "|", one.get("author"))
    print("    ", (one.get("text") or "")[:160])
if r.get("google_summary"):
    print("GOOGLE'S OWN SUMMARY CAME BACK:", r.get("google_summary")[:300])
    print("   disclosure:", r.get("google_summary_disclosure"))
elif r.get("google_summary_asked"):
    print("Google's own summary: asked for, NOT returned for this place.")
else:
    print("Google's own summary: the request that asked for it was refused; read without it.")
print("Kept on our side:", d.get("kept") or "nothing")
print("(Reviews: Google Maps. Shown here for the check only, not stored.)")
PY
rm -f "$OUT"
