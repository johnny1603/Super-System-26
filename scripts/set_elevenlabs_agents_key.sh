#!/usr/bin/env bash
# One-time: give the service uallak's OWN voice-vendor key, for voice conversation and read-aloud
# (core/voice_agents, docs/VOICE.md). Never a client's key.
#
#   bash scripts/set_elevenlabs_agents_key.sh
#
# - Asks for the key with hidden input (nothing on screen, in shell history or on disk); it goes straight into
#   Secret Manager through a pipe.
# - The service reads it as ELEVENLABS_AGENTS_KEY (one `gcloud run services update`, one new revision).
# - Run it again to rotate the key. Your usual deploy command keeps the reference.
# The key needs: Text to Speech, and the agents / conversational permissions (to create the agent and open conversations).
set -euo pipefail

PROJECT=super-system-500410
REGION=me-west1
SERVICE=super-system
SECRET=ELEVENLABS_AGENTS_KEY

gcloud config set project "$PROJECT" >/dev/null

read -r -s -p "ElevenLabs API key (uallak's own workspace): " KEY; echo
KEY=$(printf '%s' "$KEY" | tr -d '[:space:]')
if [ -z "$KEY" ]; then
  echo "No key. Nothing changed."; exit 1
fi

echo "== 1. Check the key with the vendor (lists the voices: free, changes nothing)"
CODE=$(printf 'xi-api-key: %s\n' "$KEY" | curl -s -o /dev/null -w '%{http_code}' -H @- "https://api.elevenlabs.io/v1/voices" || true)
case "$CODE" in
  401|403) echo "The vendor refused this key ($CODE). Nothing changed."; unset KEY; exit 1 ;;
  200)     echo "Key accepted." ;;
  *)       echo "The vendor answered $CODE. Storing anyway." ;;
esac

RUNTIME_SA=$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" \
  --format='value(spec.template.spec.serviceAccountName)')
if [ -z "$RUNTIME_SA" ]; then
  RUNTIME_SA="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
fi

echo "== 2. Secret Manager"
gcloud services enable secretmanager.googleapis.com --project "$PROJECT" >/dev/null
if ! gcloud secrets describe "$SECRET" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud secrets create "$SECRET" --project "$PROJECT" --replication-policy automatic >/dev/null
  echo "Secret $SECRET created."
fi
printf '%s' "$KEY" | gcloud secrets versions add "$SECRET" --project "$PROJECT" --data-file=- >/dev/null
unset KEY
VERSION=$(gcloud secrets versions list "$SECRET" --project "$PROJECT" --filter='state=ENABLED' \
  --sort-by='~createTime' --limit=1 --format='value(name.basename())')
echo "Stored as $SECRET version $VERSION."

echo "== 3. Let the service read it ($RUNTIME_SA)"
gcloud secrets add-iam-policy-binding "$SECRET" --project "$PROJECT" --quiet \
  --member "serviceAccount:$RUNTIME_SA" --role roles/secretmanager.secretAccessor >/dev/null

echo "== 4. Point the service at it (one new revision)"
gcloud run services update "$SERVICE" --region "$REGION" --project "$PROJECT" --quiet \
  --update-secrets "$SECRET=$SECRET:$VERSION" >/dev/null

echo "OK: $SERVICE reads $SECRET from Secret Manager ($SECRET:$VERSION)."
echo "Next: bash scripts/voice_setup.sh   (a dry run), then: bash scripts/voice_setup.sh run"
