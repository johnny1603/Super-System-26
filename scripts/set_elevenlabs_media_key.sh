#!/usr/bin/env bash
# One-time: give the service uallak's OWN key for MUSIC and NARRATION VOICES the media agent produces for clients
# (core/production_house, docs/WORK-REQUESTS.md). It is NOT the voice-conversation key
# (scripts/set_elevenlabs_agents_key.sh) and never a client's own key.
#
#   bash scripts/set_elevenlabs_media_key.sh
#
# - Asks for the key with hidden input (nothing on screen, in shell history or on disk); it goes straight into
#   Secret Manager through a pipe.
# - The service reads it as ELEVENLABS_MEDIA_KEY (one `gcloud run services update`, one new revision).
# - Run it again to rotate the key. Your usual deploy command keeps the reference.
# The key needs: Text to Speech and Music.
set -euo pipefail

PROJECT=super-system-500410
REGION=me-west1
SERVICE=super-system
SECRET=ELEVENLABS_MEDIA_KEY

gcloud config set project "$PROJECT" >/dev/null

read -r -s -p "The media key (the one named Uallak Media for clients): " KEY; echo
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
echo "Next: nothing. Music and narration requests to the media agent now have a key."
