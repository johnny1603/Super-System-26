#!/usr/bin/env bash
# READ ONLY: WHAT OUR VOICE ENDPOINT RETURNED to each call of the vendor, straight from the service's own log lines
# (`[voice_llm] ...`, core/voice_session.answered / refused; docs/VOICE.md). One line per call of the vendor:
#   conv=<the vendor's conversation id> session=<ours> leg=<connection> status=<HTTP> bytes=<sent> spoken_chars=<n>
#   empty=yes|no kind=<answer|holding|quick|still_working|skip_turn|empty> why=<when empty> first_byte_ms= total_ms=
#   ended=done|cancelled|error:<type>
#
#   bash scripts/voice_llm_log.sh                 the last two days
#   bash scripts/voice_llm_log.sh conv_4401...    only the lines of one conversation of the vendor
#   bash scripts/voice_llm_log.sh "" 7            the last 7 days
#
# The same entries sit on each call's stored row (bash scripts/voice_trace.sh 27). This reads the log instead, so it
# also shows a call whose row could not be written. Numbers and names only - never a word that was said, never a key.
# Run in Cloud Shell.
set -u
PROJECT="super-system-500410"
SERVICE="super-system"
CONV="${1:-}"
DAYS="${2:-2}"
case "$CONV" in *[!A-Za-z0-9_-]*) echo "That is not a conversation id."; exit 1 ;; esac
case "$DAYS" in ""|*[!0-9]*) echo "The number of days is a number."; exit 1 ;; esac

FILTER="resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\" AND textPayload:\"[voice_llm]\""
[ -n "$CONV" ] && FILTER="$FILTER AND textPayload:\"conv=$CONV\""

gcloud logging read "$FILTER" --project "$PROJECT" --freshness="${DAYS}d" --limit 300 --order asc \
  --format='value(timestamp,textPayload)' || { echo "The log was not read."; exit 1; }
echo
echo "(empty=yes on a line with heard_chars above 0 is a real turn that got no words - that is the fault to look at.)"
