#!/usr/bin/env bash
# THE ONE WAY a script of ours reads the admin key. Sourced, never run:
#
#   . "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
#   load_admin_key
#   [ -n "$AK" ] || { echo "No ADMIN_KEY - nothing sent."; exit 1; }
#
# SOURCING IT IS ENOUGH (2026-12-07). Which deployment it reads is decided HERE, so no caller has to know: the three
# values below are this deployment's, and each one is taken from the environment when it is set there
# (SERVICE=other bash scripts/x.sh). A caller that set none of them died under `set -u` with "SERVICE: unbound
# variable" before doing anything (scripts/reviews_check.sh) - tests/test_admin_key_scripts.py sources this file in
# an empty environment and fails on that message.
#
# The key comes from gcloud, or - only at a terminal - from a hidden paste. It is never read from a pipe: a script
# that sources this must leave its standard input alone before load_admin_key, or the paste has nothing to read.
#
# ADMIN_KEY on the Cloud Run service is EITHER a Secret Manager reference
# (valueFrom.secretKeyRef: the secret's name and its version) OR a plain value.
# Both are read here. A script that looks only for a plain value reports a key
# that IS there as missing (2026-12-04, twice) - so no script reads the service
# env for ADMIN_KEY by itself: tests/test_admin_key_scripts.py fails if one does.
#
# The key is never printed. Every line this prints says what was actually found,
# and goes to stderr so it can never end up inside a captured value.

: "${PROJECT:=super-system-500410}"
: "${SERVICE:=super-system}"
: "${REGION:=me-west1}"

load_admin_key() {
  : "${PROJECT:=super-system-500410}" "${SERVICE:=super-system}" "${REGION:=me-west1}"    # a caller may have unset one since
  AK=""
  local desc="" ref="" kind="" name="" version="" why=""
  desc=$(gcloud run services describe "$SERVICE" --region "$REGION" --project="$PROJECT" --format=json 2>/dev/null)
  if [ -z "$desc" ]; then
    why="the Cloud Run service $SERVICE ($REGION, project $PROJECT) could not be read at all - gcloud answered nothing (check: gcloud auth list, and the project). Whether ADMIN_KEY is set there is NOT known"
  else
    ref=$(printf '%s' "$desc" | python3 -c '
import json, sys
try:
    env = json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env", [])
except Exception:
    print("unreadable")
    sys.exit()
entry = next((e for e in env if e.get("name") == "ADMIN_KEY"), None)
if not entry:
    print("none")
elif "valueFrom" in entry:
    r = (entry.get("valueFrom") or {}).get("secretKeyRef") or {}
    print("secret", r.get("name") or "-", r.get("key") or "latest")
else:
    print("plain")
' 2>/dev/null)
    read -r kind name version <<< "$ref"
    case "$kind" in
      secret)
        AK=$(gcloud secrets versions access "$version" --secret="$name" --project="$PROJECT" 2>/dev/null)
        if [ -n "$AK" ]; then
          echo "Admin key: read from Secret Manager (secret $name, version $version)." >&2
        else
          why="ADMIN_KEY IS set on $SERVICE, as a Secret Manager reference (secret $name, version $version), but this account could not read that secret's value (it needs the Secret Manager Secret Accessor role on it)"
        fi ;;
      plain)
        AK=$(printf '%s' "$desc" | python3 -c '
import json, sys
env = json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env", [])
print(next((e.get("value", "") for e in env if e.get("name") == "ADMIN_KEY"), ""))
' 2>/dev/null)
        if [ -n "$AK" ]; then
          echo "Admin key: read from the service env (a plain value on $SERVICE, not in Secret Manager)." >&2
        else
          why="ADMIN_KEY is on $SERVICE as a plain value and that value is empty"
        fi ;;
      none)
        why="ADMIN_KEY is not set on $SERVICE in any form (no plain value and no Secret Manager reference)" ;;
      *)
        why="the Cloud Run answer for $SERVICE could not be parsed (is python3 here?). Whether ADMIN_KEY is set there is NOT known" ;;
    esac
  fi
  desc=""
  if [ -z "$AK" ]; then
    echo "Admin key NOT read: $why." >&2
    if [ -t 0 ]; then
      read -rsp "Paste ADMIN_KEY (hidden) and press Enter to go on, or just Enter to stop: " AK
      echo >&2
    fi
  fi
  [ -n "$AK" ]
}
