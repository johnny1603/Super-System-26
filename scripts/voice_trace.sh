#!/usr/bin/env bash
# READ ONLY: WHERE THE WAIT IN ONE VOICE CALL WENT, turn by turn (core/voice_trace, docs/VOICE.md).
#   bash scripts/voice_trace.sh            the latest ended call
#   bash scripts/voice_trace.sh 27         the latest ended call of client 27
#   bash scripts/voice_trace.sh 27 SESSION one named call (the ids are listed at the bottom of every run)
#   bash scripts/voice_trace.sh 27 conv_...  the call that holds this conversation id of the VENDOR
# Every run also prints WHAT OUR ENDPOINT RETURNED to each call of the vendor: status, bytes, empty or not, time to
# the first byte, how it ended - keyed to the vendor's conversation id (calls from 2026-12-12 on).
# Stored figures only: nothing is sent to the vendor or to a model. Numbers and names - never a word that was said.
# A part that was not measured prints as "not measured", never as zero. Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"
CLIENT="${1:-}"
SESSION="${2:-}"
case "$CLIENT" in ""|*[!0-9]*) [ -n "$CLIENT" ] && { echo "The client id is a number."; exit 1; } ;; esac
case "$SESSION" in *[!A-Za-z0-9_-]*) echo "That is not a call id."; exit 1 ;; esac

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

OUT=$(mktemp)
QUERY=""
[ -n "$CLIENT" ] && QUERY="client_id=$CLIENT"
case "$SESSION" in
  conv_*) QUERY="$QUERY&conversation=$SESSION" ;;
  ?*)     QUERY="$QUERY&session=$SESSION" ;;
esac
STATUS=$(curl -s -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/voice/trace?$QUERY")
unset AK
echo "HTTP $STATUS  (a read of stored figures)"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
show = lambda v, unit=" s": "not measured" if v is None else f"{v}{unit}"
if not d.get("available"):
    print("No call to show:", d.get("why") or "no readable answer (see the HTTP status above)")
else:
    c = d["call"]
    print(f"\nCALL {d['session']}  agent {c.get('agent')}  started {c.get('started_at')}  {show(c.get('seconds'))} by our clock")
    print(f"  real turns: {c.get('real_turns')}   wordless turns given no reply: {c.get('wordless_turns_given_no_reply')}   page marks: {c.get('page_marks')}")
    for leg in c.get("reconnections") or []:
        print(f"  the line dropped at {leg.get('at_s')} s and was reconnected - reason: {leg.get('why') or '-'}")
    for n, t in enumerate(c.get("turns") or [], 1):
        p, a = t.get("parts_seconds") or {}, t.get("the_answer") or {}
        print(f"\nTURN {n}  (the client said {t.get('heard_chars')} characters)")
        print(f"  the client's words on the page -> the turn reached our server:  {show(p.get('page_words_appeared_to_server_got_the_turn_s'))}   [two clocks]")
        print(f"  stood in line behind an earlier turn:                           {show(p.get('stood_in_line_s'))}")
        print(f"  THE AGENT'S OWN TURN:                                           {show(p.get('the_agents_turn_s'))}")
        inside = t.get("inside_the_agents_turn")
        if isinstance(inside, dict):
            print(f"      route {inside.get('route') or '-'}, model {inside.get('model') or '-'}")
            for name, s in sorted((inside.get("stages_seconds") or {}).items(), key=lambda kv: -kv[1]):
                print(f"      stage {name:<10} {s} s")
            for call in inside.get("model_calls") or []:
                print(f"      model call  {call.get('model')}  {call.get('seconds')} s  (in {call.get('tokens_in')}, out {call.get('tokens_out')}, {call.get('kind')})")
            reads = inside.get("data_reads_side_by_side") or []
            if reads:
                print("      data reads inside the turn (side by side - they say which is slow, they do not add up):")
                for r in reads[:12]:
                    print(f"        {r.get('name'):<34} {r.get('seconds')} s{'  FAILED' if r.get('failed') else ''}")
        else:
            print(f"      {inside}")
        h = t.get("said_he_is_looking_into_it")
        if h:
            print(f"  said he is looking into it after {show(h.get('after_s'))} - in his own words: {'yes' if h.get('in_his_own_words') else 'NO, the fixed line (' + str(h.get('why_not') or 'reason not recorded') + ')'}")
        if a.get("spoken"):
            print(f"  the answer was ready -> handed to the line:                     {show(p.get('answer_ready_to_handed_to_the_line_s'))}   ({a.get('how')})")
            print(f"  handed to the line -> speech started on the page:               {show(p.get('handed_to_the_line_to_speech_started_s'))}   [two clocks]")
            print(f"  WHOLE WAIT, the client's words on the page -> speech started:   {show(a.get('seconds_from_the_clients_words_on_the_page_to_speech'))}")
            print(f"  (our server alone, the turn reaching us -> the answer handed over: {show(a.get('seconds_from_the_turn_reaching_us'))})")
        else:
            print(f"  THE ANSWER WAS NEVER SPOKEN. It was ready {show(a.get('ready_after_s'))} after the turn reached us. {a.get('what_happened')}")
        m = t.get("most_of_the_wait") or {}
        if m:
            print(f"  >> most of this turn's wait: {m.get('part')} ({m.get('seconds')} s)")
    log = c.get("endpoint_log") or []
    print(f"\nWHAT OUR ENDPOINT RETURNED to each call of the vendor ({len(log)} calls; vendor conversations: {', '.join(c.get('vendor_conversations') or []) or 'not recorded'}):")
    for e in log:
        words = f"{e.get('spoken_chars')} spoken characters" if e.get("spoken_chars") else f"EMPTY ({e.get('why') or 'reason not recorded'})"
        print(f"  {e.get('at')}  {e.get('conv')}  connection {e.get('leg')}  HTTP {e.get('status')}  {e.get('bytes')} bytes  {words}"
              f"  [{e.get('kind')}]  first byte {show(e.get('first_byte_ms'), ' ms')}  whole {show(e.get('total_ms'), ' ms')}  ended: {e.get('ended')}"
              f"  heard {e.get('heard_chars')} chars{'  (the page nudge)' if e.get('nudge') else ''}")
    if not log:
        print("  none recorded (a call before 2026-12-12, or the vendor never called our endpoint in it)")
    print(f"  greetings / thanks answered at once by a line of ours: {c.get('quick_lines')}")
    print("\nNot measurable from here (never estimated):")
    for line in c.get("not_measurable_from_here") or []:
        print(" -", line)
    print(" -", c.get("two_clocks"))
fails = d.get("failed_to_start") or []
print("\nCalls that did NOT start (the page's own report; stage: start=our server, sdk=the voice library, connect=the vendor line, call=after connecting):")
for f in fails:
    print(f"  {f.get('at')}  client {f.get('client_id')}  {f.get('persona')}  stage {f.get('stage')}  {f.get('code')}")
if not fails:
    print("  none recorded")
refused = d.get("refused_calls") or []
print("\nCalls of the vendor our endpoint REFUSED (HTTP 401; the vendor shows them only as 'custom_llm generation failed'):")
for r in refused:
    print(f"  {r.get('at')}  {r.get('conv')}  HTTP {r.get('status')}  {r.get('code')}  session {r.get('session') or 'not named'}")
if not refused:
    print("  none recorded")
print("\nRecent calls:")
for r in d.get("recent") or []:
    print(f"  {r.get('session')}  client {r.get('client_id')}  {r.get('agent')}  {r.get('started_at')}  {r.get('seconds')} s")
PY
rm -f "$OUT"
