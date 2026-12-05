#!/usr/bin/env bash
# The owner's CONTROLLED COMPARISON of one phrase read three ways at the same time (core/serp_compare):
# live depth 10, queued depth 10, queued depth 100 - every element the vendor returns, side by side.
#   bash scripts/serp_compare.sh 27 cost                               # what a run costs. Sends nothing.
#   bash scripts/serp_compare.sh 27 start SPEND "phrase 1" "phrase 2" "phrase 3"    # REAL MONEY, at most 3 phrases
#   bash scripts/serp_compare.sh 27 collect                            # look at the queued reads (free), then print
#   bash scripts/serp_compare.sh 27 show                               # print what is stored (free)
#   bash scripts/serp_compare.sh 27 reread                             # fetch the QUEUED answers anew by task id (free), keep them whole
#   bash scripts/serp_compare.sh 27 reparse                            # read the stored whole answers again (free, calls nobody)
#   bash scripts/serp_compare.sh 27 live SPEND                         # REAL MONEY: only the live reads again, 0.004 USD a phrase
# start and live ANSWER AT ONCE with a run id; the reads are background work on the server. The script then looks at
# the stored run (free) every 10 seconds until it is finished, and prints how long each live read took.
# A run reads each phrase three ways, all ten deep: live, the standard queue, the high-priority queue.
# Every read asks the vendor to resolve poisoned result pages (resolve_poisoned_results), which adds the price of one
# results page to each read. Listed cost: 0.0076 USD a phrase, 0.0228 USD for three; the code refuses anything listed above 0.20 USD.
# It is no audit: no stored audit is touched and no client is told. Never prints the admin key. Run in Cloud Shell.
set -u

ID="${1:-}"
MODE="${2:-show}"
USAGE='Usage: bash scripts/serp_compare.sh CLIENT_ID cost|show|collect|reread|reparse|live SPEND|start SPEND "phrase" ["phrase" ["phrase"]]'
case "$ID" in ''|*[!0-9]*) echo "$USAGE"; exit 1 ;; esac
case "$MODE" in cost|show|collect|reread|reparse|live|start) ;; *) echo "$USAGE"; exit 1 ;; esac

if [ "$MODE" = "cost" ]; then
  echo "Per phrase: live depth 10 = 0.004 USD, standard queue depth 10 = 0.0012 USD, high-priority queue depth 10 = 0.0024 USD."
  echo "Each is the vendor's listed price (read 2026-12-05) plus one results page at the same rate: every read now asks the vendor to resolve poisoned result pages, and its documentation says that adds the price of one page. The real charge is the vendor's own cost figure."
  echo "Three phrases: 0.0228 USD. The code refuses a run listed above 0.20 USD. Nothing was sent."
  echo "Only the live reads again (live SPEND): 0.004 USD a phrase, 0.012 USD for three. reread and reparse are free."
  exit 0
fi

PROJECT="super-system-500410"
SERVICE="super-system"
REGION="me-west1"
URL="https://app.uallak.com/api/admin/serp-compare/$ID"

BODY=$(mktemp)
if [ "$MODE" = "live" ]; then
  if [ "${3:-}" != "SPEND" ]; then
    echo "$USAGE"
    echo "Sending the live reads again spends real money (0.004 USD a phrase, 0.012 USD for three): the word SPEND is required."
    rm -f "$BODY"
    exit 1
  fi
  echo '{"confirm": "SPEND"}' > "$BODY"
fi
if [ "$MODE" = "start" ]; then
  if [ "${3:-}" != "SPEND" ] || [ $# -lt 4 ] || [ $# -gt 6 ]; then
    echo "$USAGE"
    echo "A start spends real money (about 0.011 USD for three phrases): the word SPEND and one to three phrases are required."
    rm -f "$BODY"
    exit 1
  fi
  shift 3
  python3 -c 'import json, sys; json.dump({"confirm": "SPEND", "phrases": sys.argv[2:]}, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False)' "$BODY" "$@"
fi

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  rm -f "$BODY"
  exit 1
fi

OUT=$(mktemp)
case "$MODE" in
  start)   STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" --data-binary "@$BODY" "$URL/start") ;;
  collect) STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL/collect") ;;
  reread)  STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL/collect?again=true") ;;
  reparse) STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" "$URL/collect?reparse=true") ;;
  live)    STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -X POST -H "X-Admin-Key: $AK" -H "Content-Type: application/json" --data-binary "@$BODY" "$URL/live") ;;
  *)       STATUS=$(curl -s -m 120 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL") ;;
esac
echo "HTTP $STATUS"
if { [ "$MODE" = "start" ] || [ "$MODE" = "live" ]; } && [ "$STATUS" = "200" ]; then
  # the reads are background work: look at the stored run (free) until it is finished - at most 12 minutes
  for _ in $(seq 1 72); do
    LINE=$(python3 -c 'import json, sys
d = (json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {})
j = d.get("job") or {}
print(("WORKING " if d.get("in_flight") else "FINISHED ") + "run " + str(j.get("id")) + " [" + str(j.get("state")) + "] " + str(j.get("doing") or ""))' "$OUT" 2>/dev/null)
    echo "$LINE"
    case "$LINE" in WORKING*) ;; *) break ;; esac
    sleep 10
    STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$URL")
  done
  case "$LINE" in WORKING*) echo "Still working after 12 minutes. Nothing is lost: bash scripts/serp_compare.sh $ID show" ;; esac
fi
unset AK
python3 - "$OUT" <<'PY'
import json, sys
try:
    body = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    body = {}
d = body.get("data") or {}
if not d:
    print("Nothing stored yet (or no readable answer): " + str(body.get("detail") or ""))
    sys.exit()
TITLES = {"live_10": "LIVE depth 10", "queue_10": "QUEUE standard 10", "queue_hi_10": "QUEUE high 10", "queue_100": "QUEUE std 100"}
READS = tuple(n for n in TITLES if any(n in e for e in d.get("phrases") or []))
W = 46
print(f"\nStarted {d.get('started_at_israel')} (Israel time)   domain {d.get('domain')}   "
      f"cost: listed {d.get('listed_cost_usd')} USD, metered {d.get('metered_cost_usd')} USD   still queued: {d.get('waiting')}")
j = d.get("job") or {}
if j:
    print(f"Run {j.get('id')} ({j.get('kind')}): {j.get('state')}"
          + (f", finished {j.get('finished_at_israel')} (Israel time)" if j.get("finished_at_israel") else "")
          + (f"   error: {j.get('error')}" if j.get("error") else "")
          + ("   STILL WORKING: the reads below are not all in yet" if d.get("in_flight") else "")
          + ("   STALE: it says it is working but started long ago; it can be started again" if d.get("stale") else ""))
lr = d.get("live_read_seconds") or {}
if lr.get("reads"):
    print(f"HOW LONG EACH LIVE READ TOOK (our own cut-off is {lr.get('cut_off')} s):")
    for r in lr["reads"]:
        print(f"   {r.get('seconds'):>6} s   [{r.get('state')}]   {r.get('phrase')}")
    print(f"   longest: {lr.get('longest')} s of {lr.get('cut_off')} s")
else:
    print("How long each live read took: not stored for this run (stored from the next run on).")
print("POSITION = place among the organic results; abs = place among all elements of the page.")
for name in READS:
    print(f"   sent, {TITLES[name]:17}: " + ", ".join(f"{k}={v}" for k, v in ((d.get('sent') or {}).get(name) or {}).items()))
print("== HOSTS OF THE CLIENT")
for h in (d.get("hosts") or {}).get("rows") or []:
    print(f"   {h.get('host'):40} client's: {str(h.get('own')):5} redirects to: {h.get('redirects_to') or '-':22} canonical: {h.get('canonical_host') or '-'}")

OWN = set((d.get("hosts") or {}).get("own") or [])

def mine(host):
    return bool(host) and any(host == o or host.endswith("." + o) for o in OWN)

def host_of(i):
    if i.get("domain"):
        return i["domain"] + ("~" if i.get("host_from") else "")          # ~ = named by the displayed address, the link was wrapped
    return "(link wrapped)" if i.get("unresolved") else ""

def cell(i):
    if i is None:
        return ""
    pos = i.get("position") if i.get("type") == "organic" else "-"
    inside = f" [{len(i['inside'])} inside]" if i.get("inside") else ""
    star = "*" if mine(i.get("domain")) and i.get("type") == "organic" else " "
    return f"{str(i.get('absolute')):>3} {str(pos):>3}{star}{str(i.get('type') or '')[:13]:13} {host_of(i)[:24]}{inside}"[:W]

for e in d.get("phrases") or []:
    print(f"\n################ {e.get('phrase')}")
    reads = {n: e.get(n) or {} for n in READS}
    for n in READS:
        r, m = reads[n], (reads[n].get("meta") or {})
        line = f"   {TITLES[n]:17} [{r.get('state')}] {r.get('detail') or (r.get('last') or {}).get('said') or ''}"
        if r.get("seconds") is not None:
            line += f" (the call took {r.get('seconds')} s)"
        if r.get("state") == "measured":
            a = r.get("addresses") or {}
            line += (f" domain={m.get('se_domain')} pages={m.get('pages_count')} elements={m.get('items_count')} "
                     f"types={','.join(m.get('item_types') or [])}\n      checked: {m.get('check_url')}"
                     f"\n      organic results with a host: {a.get('organic_with_host')} of {a.get('organic')}"
                     f" (link still wrapped: {a.get('organic_link_still_wrapped')})   whole answer stored: {r.get('raw_stored')}")
            if a.get("organic") and not a.get("organic_with_host"):
                line += "\n      !! NO organic result carries a host: this read identifies no site, and says NOTHING about the client."
        print(line)
    print("\n   " + "".join(f"{TITLES[n]:{W}} | " for n in READS))
    print("   " + "".join(f"{'abs pos type           host':{W}} | " for _ in READS))
    lists = [reads[n].get("items") or [] for n in READS]
    for k in range(max([len(x) for x in lists] + [0])):
        print("   " + "".join(f"{cell(x[k] if k < len(x) else None):{W}} | " for x in lists))
    print("\n   WHERE THE CLIENT STANDS (one matcher, every host of the client):")
    for n in READS:
        c = reads[n].get("client") or {}
        a = reads[n].get("addresses") or {}
        if reads[n].get("state") != "measured":
            print(f"   {TITLES[n]:17} not read yet")
            continue
        if a.get("organic") and not a.get("organic_with_host"):
            print(f"   {TITLES[n]:17} CANNOT BE SAID: no organic result of this read carries a host")
            continue
        organic = ", ".join(f"{o['host']} at {o['position']} (abs {o.get('absolute')})" + (" [by displayed address]" if o.get("host_from") else "")
                            for o in c.get("organic") or []) or "not among the organic results read"
        print(f"   {TITLES[n]:17} organic: {organic}")
        for o in c.get("elsewhere") or []:
            print(f"   {'':17} NOTE (not a position): {o['host']} is inside the {o['type']} element at place {o.get('absolute')} of the page ({o.get('as')})")
    print("\n   PLAUSIBILITY (the check every audit read passes):")
    for n in READS:
        s = reads[n].get("suspect") or {}
        if reads[n].get("state") == "measured":
            print(f"   {TITLES[n]:17} " + (f"SUSPECT - {s.get('reason')} ({s.get('share')})" if s else "looks like a results page for this phrase"))
    print("\n   RESTORED FROM A POISONED PAGE (organic results the vendor marked from_web):")
    for n in READS:
        r = reads[n].get("restored")
        if r:
            note = "" if r.get("asked") else "   [this read was sent WITHOUT resolve_poisoned_results]"
            if r.get("asked") and not r.get("checks_reported"):
                note = "   [the answer carries no checks on its organic results: 0 does not say the page was clean]"
            print(f"   {TITLES[n]:17} {r.get('from_web')} of {r.get('organic')} organic results{note}")
    print("\n   VENDOR TASK IDS (for the vendor's support):")
    for n in READS:
        r = reads[n]
        if r:
            print(f"   {TITLES[n]:17} {r.get('task_id') or 'not stored'}   sent {r.get('at_israel') or r.get('at') or ''} (Israel time)")
    print("\n   SITES INSIDE THE OTHER ELEMENTS (ai_overview, images, video...; * = a host of the client):")
    for n in READS:
        for i in reads[n].get("items") or []:
            if i.get("type") == "organic" or not i.get("inside"):
                continue
            sites = list(dict.fromkeys((x.get("domain") or "(link wrapped)") for x in i["inside"]))
            print(f"   {TITLES[n]:17} place {str(i.get('absolute')):>3}  {str(i.get('type')):14} " + ", ".join(("*" if mine(s) else "") + s for s in sites))
    print("\n   FULL ADDRESSES (organic results and what the client's hosts hold):")
    for n in READS:
        for i in reads[n].get("items") or []:
            if i.get("type") == "organic":
                print(f"   {TITLES[n]:17} {str(i.get('position')):>3} (abs {str(i.get('absolute')):>3}, page {i.get('page')})  {i.get('url')}")
PY
rm -f "$OUT" "$BODY"
