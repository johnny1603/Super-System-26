#!/usr/bin/env bash
# What איציק's autonomy is REALLY doing (2026-12-08), read from the running service - not from settings:
#   - is OPERATOR_AUTONOMOUS_ENABLED on IN THE VERSION THAT RUNS (the process reads it, not the console);
#   - every autonomous step and every REFUSAL (a stop that held) in the audit, for the last N hours;
#   - the commit production runs, and what is on master and not running (a deploy would carry it);
#   - his code changes and their states, his open pull requests and operator/... branches on GitHub.
#
#   bash scripts/itzik_state.sh          # the last 48 hours
#   bash scripts/itzik_state.sh 24
#
# Reads only. Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"
HOURS="${1:-48}"
case "$HOURS" in ''|*[!0-9]*) echo "hours must be a number"; exit 1 ;; esac

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

OUT=$(mktemp)
STATUS=$(curl -s -m 90 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/autonomy/state?hours=$HOURS")
unset AK
echo "HTTP $STATUS"
python3 - "$OUT" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8")).get("data") or {}
except Exception:
    d = {}
if not d:
    print("No readable answer (see the HTTP status above). HTTP 404 = this version is not deployed yet.")
    sys.exit()
print(f"\nAUTONOMY in the running version: {'ON' if d.get('autonomy_live_in_this_version') else 'OFF'}")
print(f"\nSince {d.get('since', '')[:16]} UTC:")
refusals = d.get("refusals") or []
print(f"  stops that held (REFUSED): {len(refusals)}")
for r in refusals:
    print(f"    {str(r.get('at'))[:16]}  {r.get('entry')}")
steps = [r for r in d.get("autonomous_audit") or [] if r not in refusals]
print(f"  other autonomous / closing steps: {len(steps)}")
for r in steps[:30]:
    print(f"    {str(r.get('at'))[:16]}  {r.get('entry')}")
if d.get("audit_error"):
    print(f"  the audit could not be read ({d['audit_error']})")
esc = d.get("escalations")
if esc:
    print(f"\nProblems passed to him: {json.dumps(esc, ensure_ascii=False)}")
w = d.get("what_is_running") or {}
print(f"\nRUNNING: {str(w.get('running') or 'unknown')[:12]}   MASTER: {str(w.get('master') or '?')[:12]}")
if not w.get("known"):
    print(f"  cannot compare: {w.get('why')}")
else:
    commits = w.get("commits") or []
    print(f"  on master and NOT running: {len(commits)}")
    for c in commits[:20]:
        print(f"    {c['sha'][:7]}  {c['title']}")
changes = d.get("changes") or []
openish = [c for c in changes if c.get("status") in ("proposed", "pr_open", "merged", "deploying", "deploy_failed", "deploy_held")]
print(f"\nHIS CHANGES not finished: {len(openish)} (of the last {len(changes)})")
for c in openish:
    print(f"  #{c.get('id')}  {c.get('status'):<13} PR {c.get('pr_number') or '-'}  {c.get('title')}"
          f"{'  [autonomous]' if c.get('autonomous') else ''}{'  ' + str(c.get('error')) if c.get('error') else ''}")
if d.get("github_error"):
    print(f"\nGitHub could not be read: {d['github_error']}")
else:
    prs = d.get("open_prs") or []
    print(f"\nOPEN pull requests on operator/ branches: {len(prs)}")
    for p in prs:
        print(f"  #{p.get('number')}  {p.get('branch')}  {p.get('title')}  {p.get('url')}")
    branches = d.get("branches") or []
    print(f"operator/ branches on GitHub: {len(branches)}  {' '.join(branches[:20])}")
PY
rm -f "$OUT"
