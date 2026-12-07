#!/usr/bin/env bash
# The owner's switch: may the operator fix CODE and DEPLOY without your emailed code, for a problem another agent
# passed to him (core/technical_escalation, core/operator_changes, docs/WORK-REQUESTS.md)?
#
#   bash scripts/set_itzik_autonomy.sh status
#   bash scripts/set_itzik_autonomy.sh on
#   bash scripts/set_itzik_autonomy.sh off
#
# OFF (the default): he investigates and prepares the change; it waits for your code as always.
# ON: pull request -> the tests must pass -> merge -> deploy, with no code. He reports to you afterwards.
# Whatever this says, he never ships a change that deletes data or touches keys or secrets, never retries a deploy
# that failed, and never deploys while master carries anything else that is not running: those wait for you.
# One new revision. Prints no secret (there is none here). What happened since: bash scripts/itzik_state.sh
set -euo pipefail

PROJECT=super-system-500410
REGION=me-west1
SERVICE=super-system
NAME=OPERATOR_AUTONOMOUS_ENABLED

current() {
  gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format=json \
    | python3 -c 'import json,sys
env = json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env") or []
print(next((str(e.get("value") or "") for e in env if e.get("name") == sys.argv[1]), ""))' "$NAME"
}

case "${1:-status}" in
  status)
    VALUE=$(current)
    case "$(printf '%s' "$VALUE" | tr 'A-Z' 'a-z')" in
      1|true|yes|on) echo "ON: he fixes code and deploys without your code." ;;
      *)             echo "OFF: a code change waits for your emailed code." ;;
    esac ;;
  on)
    gcloud run services update "$SERVICE" --region "$REGION" --project "$PROJECT" --quiet --update-env-vars "$NAME=1" >/dev/null
    echo "ON. To turn it off: bash scripts/set_itzik_autonomy.sh off" ;;
  off)
    gcloud run services update "$SERVICE" --region "$REGION" --project "$PROJECT" --quiet --remove-env-vars "$NAME" >/dev/null
    echo "OFF." ;;
  *) echo "status | on | off"; exit 1 ;;
esac
