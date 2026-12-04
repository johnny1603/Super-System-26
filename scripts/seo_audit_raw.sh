#!/usr/bin/env bash
# What a client's STORED audit holds, phrase by phrase, for the owner's diagnosis (core/seo_audit.raw_view).
#   bash scripts/seo_audit_raw.sh 27
# READS ONLY: no search read is bought, nothing is stored, no client is told. The client's hosts are visited once
# each (an ordinary page request). Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
case "$ID" in ''|*[!0-9]*) echo "Usage: bash scripts/seo_audit_raw.sh CLIENT_ID"; exit 1 ;; esac

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/seo-audit/raw/$ID"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing read."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
audits = d.get("audits") or []
if not audits:
    print("No stored audit for this client (or no readable answer).")
    sys.exit()

def params(p):
    return ", ".join(f"{k}={v}" for k, v in p.items()) if isinstance(p, dict) else str(p)

for a in audits:
    print(f"\n######## AUDIT: {a.get('which')}   built {a.get('built_at_israel')} (Israel time)   domain {a.get('domain')}   language {a.get('language')}")
    hosts = a.get("hosts") or {}
    print("== HOSTS (visited now)")
    for h in hosts.get("rows") or []:
        print(f"   {h.get('host'):40} seen in: {h.get('seen_in'):10} client's: {str(h.get('own')):5} "
              f"redirects to: {h.get('redirects_to') or '-':25} canonical: {h.get('canonical_host') or '-':25} [{h.get('state')}]")
    for r in a.get("phrases") or []:
        print(f"\n-- {r.get('phrase')}   [origin: {r.get('origin')}; volume: {r.get('volume')}]")
        print(f"   stored: {r.get('state')}  position: {r.get('position')}  {r.get('detail') or ''}")
        read = r.get("read")
        if isinstance(read, dict):
            print(f"   results that came back: {read.get('items')} items, {read.get('organic')} organic, {read.get('hidden')} with no readable address")
        else:
            print(f"   results that came back: {read}   (distinct sites kept above the client: {r.get('domains_above_stored')})")
        print("   first ten:")
        for p in r.get("first_ten") or []:
            print(f"     {p.get('position'):>3}  {p.get('host'):40} {p.get('url')}")
        own = r.get("client_hosts_found") or []
        print("   client's hosts in these results: " + (", ".join(f"{h['host']} at {h['position']}" for h in own) or "NONE"))
        named = r.get("same_name_hosts_found") or []
        if named:
            print("   hosts carrying the client's name: " + ", ".join(f"{h['host']} at {h['position']}" for h in named))
        print(f"   SENT (stored):        {params(r.get('sent'))}")
        print(f"   queued read sends:    {params(r.get('queue_request_now'))}")
        print(f"   live probe sends:     {params(r.get('live_probe_request_now'))}")
    print(f"\n   NOTE: {((a.get('phrases') or [{}])[0]).get('not_sent_by_either', '')}")
PY
rm -f "$OUT"
