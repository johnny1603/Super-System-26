#!/usr/bin/env bash
# THE ONE DEPLOY of super-system (2026-12-08). Every deploy goes through here - the owner's and the operator's:
#
#   cd /home/johnosaki94/super-system && git pull && bash scripts/deploy.sh      (the owner, in Cloud Shell)
#   bash scripts/deploy.sh --sha <40-hex commit> --yes                            (.github/workflows/deploy.yml)
#
# 1. ONE SOURCE OF SETTINGS: deploy/cloud_run.env (service, region, port, memory). Nothing here or in the workflow
#    sets a value of its own (tests/test_deploy_settings.py).
# 2. THE BUILD RECORDS ITS COMMIT: BUILD_COMMIT is written into the uploaded source, so the running service knows
#    exactly which commit it is (core/cloud_ops.running_commit) - after a manual deploy too. To keep that stamp
#    true, a checkout with changes to tracked files, or a commit that is not on origin/master, is NOT deployed.
# 3. YOU SEE WHAT GOES UP: before a manual deploy this prints every commit on the way from what runs now to what
#    is deployed - and every change of the operator that is merged and not running (a deploy carries it) - and
#    asks. The workflow (--yes) does not ask: the operator's own check (core/operator_changes.undeployed) ran first.
# 4. A deploy always ends serving the new revision (a rollback pinned traffic to an old one).
#
# Never prints a key. Leaves no BUILD_COMMIT behind in the checkout.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE/.."

. deploy/cloud_run.env
for v in PROJECT SERVICE REGION PORT MEMORY; do
  [ -n "${!v:-}" ] || { echo "deploy/cloud_run.env has no $v - nothing deployed."; exit 1; }
done

SHA=""
YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --sha) SHA="${2:-}"; shift 2 ;;
    --yes) YES=1; shift ;;
    *) echo "unknown argument: $1 (use --sha <commit> and/or --yes)"; exit 1 ;;
  esac
done

HEAD_SHA=$(git rev-parse HEAD)
[ -n "$SHA" ] || SHA="$HEAD_SHA"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "not a full commit SHA: $SHA - nothing deployed."; exit 1; }
[ "$SHA" = "$HEAD_SHA" ] || { echo "the checkout is at $HEAD_SHA, not $SHA - nothing deployed."; exit 1; }

# The stamp must be the truth: what is uploaded is exactly this commit
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "This checkout has changes to tracked files that are not in a commit:"
  git status --short --untracked-files=no
  echo "Nothing deployed: the running version would not be the commit it says. Commit and push them, or: git stash"
  exit 1
fi
git fetch -q origin master
if ! git merge-base --is-ancestor "$SHA" origin/master; then
  echo "Commit ${SHA:0:7} is not on origin/master (a local commit that was not pushed?) - nothing deployed."
  exit 1
fi
UNTRACKED=$(git ls-files --others --exclude-standard | grep -v '^BUILD_COMMIT$' || true)
if [ -n "$UNTRACKED" ]; then
  echo "Note: files that are in no commit would be uploaded too (they are not part of ${SHA:0:7}):"
  echo "$UNTRACKED" | sed -n '1,20p' | sed 's/^/  /'
fi

if [ "$YES" -ne 1 ]; then
  BASE="https://app.uallak.com"
  RUNNING=""
  INFO=$(mktemp)
  . "$HERE/lib/admin_key.sh"
  if load_admin_key; then
    curl -s -m 30 -o "$INFO" -H "X-Admin-Key: $AK" "$BASE/api/admin/running-build" || true
  fi
  unset AK
  RUNNING=$(python3 - "$INFO" <<'PY'
import json, re, sys
try:
    commit = (json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}).get("commit") or ""
except Exception:
    commit = ""
print(commit if re.fullmatch(r"[0-9a-f]{40}", commit) else "")
PY
)
  echo
  if [ -z "$RUNNING" ]; then
    echo "What runs now is NOT known (the running version recorded no commit, or it could not be read)."
    echo "Deploying ${SHA:0:7}; the last commits on master:"
    git log --oneline -10 "$SHA"
  elif [ "$RUNNING" = "$SHA" ]; then
    echo "Production already runs ${SHA:0:7}. Deploying it again changes no code."
  elif git merge-base --is-ancestor "$RUNNING" "$SHA" 2>/dev/null; then
    N=$(git rev-list --count "$RUNNING..$SHA")
    echo "Production runs ${RUNNING:0:7}. This deploy puts up $N commit(s):"
    git log --oneline "$RUNNING..$SHA" | sed 's/^/  /'
    if [ -n "$(git log --format=%s "$RUNNING..$SHA" | grep 'איציק' || true)" ]; then
      echo "  (commits whose title names איציק are the operator's changes)"
    fi
  else
    echo "Production runs ${RUNNING:0:7}, which is NOT under ${SHA:0:7} (a rollback, or history moved)."
    echo "Deploying ${SHA:0:7} replaces it. The last commits on master:"
    git log --oneline -10 "$SHA"
  fi
  python3 - "$INFO" <<'PY'
import json, sys
try:
    held = (json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}).get("merged_not_deployed") or []
except Exception:
    held = []
for c in held:
    print(f"  ! the operator's change #{c.get('id')} \"{c.get('title')}\" was merged "
          f"({str(c.get('merge_sha') or '')[:7]}) and never deployed: it goes up with this deploy")
PY
  rm -f "$INFO"
  echo
  read -r -p "Deploy ${SHA:0:7} to $SERVICE ($REGION, memory $MEMORY)? [y/N] " ANSWER
  case "$ANSWER" in y|Y|yes|YES) ;; *) echo "Nothing deployed."; exit 0 ;; esac
fi

echo "$SHA" > BUILD_COMMIT
trap 'rm -f BUILD_COMMIT' EXIT

gcloud run deploy "$SERVICE" --source . --project "$PROJECT" --region "$REGION" --platform managed \
  --port "$PORT" --memory "$MEMORY" --quiet
# A rollback pins traffic to an old revision; a deploy always ends on the new one
gcloud run services update-traffic "$SERVICE" --project "$PROJECT" --region "$REGION" --to-latest --quiet

echo "Deployed ${SHA:0:7} ($SERVICE, $REGION, memory $MEMORY). The service records it: איציק sees which commit runs."
