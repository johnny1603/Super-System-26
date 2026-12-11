#!/usr/bin/env bash
# READ ONLY: what an agent told a client it could not do yet, and whether a request to the operator REALLY stands
# behind it (core/no_wall, core/operator_history.desk).
#   bash scripts/owed_answers.sh        # every client
#   bash scripts/owed_answers.sh 27     # one client
# Never prints a key. Run in Cloud Shell.
set -u
BASE="https://app.uallak.com"

. "$(dirname "${BASH_SOURCE[0]}")/lib/admin_key.sh"
load_admin_key
if [ -z "$AK" ]; then
  echo "No ADMIN_KEY - nothing sent."
  exit 1
fi

ARG="${1:-}"
QUERY=""
case "$ARG" in
  "") ;;
  *[!0-9]*) echo "A client id is a number."; unset AK; exit 1 ;;
  *) QUERY="?client_id=$ARG" ;;
esac

OUT=$(mktemp)
STATUS=$(curl -s -m 60 -o "$OUT" -w "%{http_code}" -H "X-Admin-Key: $AK" "$BASE/api/admin/owed-answers$QUERY")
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

def show(title, rows, line):
    print(f"\n== {title}: {len(rows)}")
    for r in rows:
        print("  " + line(r))

show("Answers owed to clients", d.get("owed_to_clients") or [], lambda r:
     f"{str(r.get('at') or '')[:16]}  client {r.get('client_id')}  {r.get('persona')}  "
     f"{'REQUEST ' + str(r.get('request_id')) if r.get('status') == 'owed' else 'NOTHING OPEN (' + str(r.get('why') or '') + ')'}"
     f"\n      asked: {str(r.get('question') or '')[:200]}\n      gap:   {str(r.get('gap') or '')[:200]}")
show("In the operator's queue, not worked yet", d.get("queue_not_worked_yet") or [], lambda r:
     f"{str(r.get('at') or '')[:16]}  from {r.get('agent') or 'system'}  client {r.get('client_id') or '-'}  request {r.get('ref')}"
     f"\n      {str(r.get('title') or '')[:220]}")
show("Requests addressed to the operator", d.get("requests_to_you") or [], lambda r:
     f"{str(r.get('at') or '')[:16]}  from {r.get('agent') or 'system'}  client {r.get('client_id') or '-'}  "
     f"{str(r.get('status')).upper()}  request {r.get('ref')}\n      {str(r.get('title') or '')[:220]}"
     + (f"\n      result: {str(r.get('detail'))[:300]}" if r.get("detail") else ""))
if d.get("unread"):
    print("\nNOT READ this time (so not shown):", "; ".join(d["unread"]))
PY
rm -f "$OUT"
