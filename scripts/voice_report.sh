#!/usr/bin/env bash
# READ ONLY: what voice cost and how fast it answered (core/voice_meter.report, docs/VOICE.md).
#   bash scripts/voice_report.sh
# Cost per minute of conversation; cost per 1,000 characters read aloud, with and without the content cache; the
# measured time of a spoken turn. A figure that was not measured prints as "not measured" - never as zero.
# Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/voice/report")
unset AK
echo "HTTP $STATUS  (a read: nothing was sent to the vendor except asking for the record of conversations that closed)"
python3 - "$OUT" <<'PY'
import json, sys
try:
    r = (json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}).get("report") or {}
except Exception:
    r = {}
if not r:
    print("No readable answer (see the HTTP status above).")
    sys.exit()
show = lambda v, unit="": "not measured" if v is None else f"{v}{unit}"
c, a = r.get("conversation") or {}, r.get("read_aloud") or {}
print(f"\nCONVERSATION  ({c.get('conversations')} conversations, {c.get('minutes_our_clock')} minutes by our clock; "
      f"{c.get('with_vendor_figures')} with the vendor's own figures, {c.get('waiting_for_vendor_figures')} still waiting)")
print(f"  per minute, vendor credits:            {show(c.get('credits_per_minute'))}")
print(f"  per minute, USD (the vendor's figure): {show(c.get('usd_per_minute_vendor_figure'))}")
print(f"  per minute, USD (from the typed rate): {show(c.get('usd_per_minute_from_typed_rate'))}")
print(f"  a spoken turn, our server ({c.get('turns')} turns): median {show(c.get('turn_seconds_median'), ' s')}, "
      f"longest {show(c.get('turn_seconds_max'), ' s')}, past the wait {c.get('turns_past_the_wait')}")
print(f"  calls the vendor ended because OUR endpoint failed (paid for nothing): {c.get('failed_on_our_side')}, "
      f"credits {show(c.get('failed_on_our_side_credits'))}")
print(f"  how calls ended (vendor record): {', '.join(f'{k}: {v}' for k, v in (c.get('ended_by') or {}).items()) or '-'}")
g = c.get("gap") or {}
print("\nTHE GAP IN A CALL: the client finished speaking -> the agent's answer started")
print(f"  BEFORE - never timed on the page. Our server's part alone, older calls ({g.get('before_server_only_turns')} turns): "
      f"median {show(g.get('before_server_only_median_seconds'), ' s')} (the line's own listening and speech are not in it)")
print(f"  AFTER  - the page's stopwatch ({g.get('timed_turns')} turns): median {show(g.get('median_seconds'), ' s')}, "
      f"slowest tenth {show(g.get('slowest_tenth_seconds'), ' s')}")
print(f"  said he is looking into it: {c.get('turns_past_the_wait')} (in his own words: {c.get('looking_in_his_own_words')}; the rest = a fixed line, his own did not arrive or pass the check); came back and spoke the answer: {c.get('came_back_and_spoke')}")
print(f"  lines that dropped and were reconnected inside the call: {c.get('reconnects')}  reasons: {', '.join(c.get('reconnect_reasons') or []) or '-'}")
print(f"\nREAD ALOUD  ({a.get('requests')} requests, {a.get('from_cache')} from the cache; {a.get('characters_read')} characters read, "
      f"{a.get('characters_sent')} sent; model {a.get('model')})")
print(f"  per 1,000 characters WITHOUT the cache: {show(a.get('credits_per_1000_chars_without_cache'), ' credits')}   "
      f"{show(a.get('usd_per_1000_chars_without_cache'), ' USD')}")
print(f"  per 1,000 characters WITH the cache:    {show(a.get('credits_per_1000_chars_with_cache'), ' credits')}   "
      f"{show(a.get('usd_per_1000_chars_with_cache'), ' USD')}")
w = a.get("wait") or {}
print(f"\nTHE WAIT BEFORE THE FIRST SOUND  ({w.get('streamed_makings_timed')} streamed makings timed on our server)")
print(f"  BEFORE - until the whole file was ready (what a press waited when we answered only then): median {show(w.get('before_whole_file_seconds_median'), ' s')}")
print(f"  AFTER  - until the first piece arrived (what a press waits now):                          median {show(w.get('after_first_piece_seconds_median'), ' s')}")
print(f"  made ahead of the press: {w.get('made_ahead')}   asked whole after a refused stream: {w.get('asked_whole_after_a_refused_stream')}")
heard = w.get("press_to_first_sound_by_source") or {}
if heard:
    names = {"stream": "streamed now", "whole": "whole file (browser cannot stream)", "server": "our server's memory",
             "device": "kept on the device", "ahead": "made ahead"}
    print("  THE CLIENT'S OWN STOPWATCH, press to first sound:")
    for key, row in heard.items():
        print(f"    {names.get(key, key)}: median {row.get('median_seconds')} s, slowest {row.get('slowest_seconds')} s ({row.get('presses')} presses)")
else:
    print("  the client's own stopwatch (press to first sound): not measured - no press since this version")
print(f"\nOne vendor credit, as you typed it: {show(r.get('usd_per_credit_typed'), ' USD')}")
for n in r.get("notes") or []:
    print(" -", n)
PY
rm -f "$OUT"
