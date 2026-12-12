# Work requests between the agents

Built 2026-12-07. **Nothing here has run live.** What an outside service allows is known only once it is asked.

## The mechanism (`core/work_requests.py`)

Any agent opens a request to another agent for work inside that agent's own domain:

    work_requests.ask("uri", "yoav", "search_volume", client_id, {"phrases": [...]}, why="organic keyword research")

The receiver does the work, the requester gets the full answer (`output`) and uses it in his own deliverable. He
stays the one who faces the client.

- **The fence.** A request is valid only for a `kind` the receiver registered himself (`register`). Anything else is
  refused `outside_domain`. Data crosses, roles do not: יואב offers `search_volume` and nothing that presents a plan.
- **The client sees nothing.** No module here writes a message, a card or an email. There is no client route.
- **On the record.** Every request, refusal and result is a row in `work_requests:<client id>` (`0` = no client):
  who, whom, what, why, the chain, the package check, the short result. Read it at `/admin/team/` or with
  `bash scripts/work_requests.sh [client id | team]`.
- **The package.** A kind may declare an `estimate` (generation credits, MEASURED from this client's own past
  pieces, or None). `package_check` compares it with what is left of the month (`governance.credits`). Over = refused
  `over_package` before anything runs. No measured cost, or no package size set for the client, is recorded as such -
  never an invented number, never a silent pass presented as a check.
- **No loops.** A request to an agent already in the chain is refused `loop`. A chain deeper than `MAX_DEPTH` (3) is
  refused `too_deep`.

What each agent does on request today: `bash scripts/work_requests.sh team`.

## Technical problems go to the operator (`core/technical_escalation.py`)

An agent that hits something broken calls `technical_escalation.report(agent, client_id, what)`. Today one caller is
wired: every TECHNICAL chat failure (`chat_fallback.alert_handoff`). The client still gets only the calm fixed line.

The problem is queued and worked inside the scheduler job `work-requests-sweep` (every 5 minutes, one problem a run):
the operator's real loop investigates and repairs what he may. He writes to the owner's conversation AFTER, built
from facts (his answer, the change's real status), never a plan.

**Code changes without the owner are OFF by default.** Until 2026-12-07 every code step was behind the owner's
emailed code, on purpose. The unattended path (pull request -> tests must pass -> merge -> deploy) exists in
`core/operator_changes.py` and runs only while the service has `OPERATOR_AUTONOMOUS_ENABLED`:

    bash scripts/set_itzik_autonomy.sh status | on | off

Off = he prepares the change and it waits for the owner's code, and the report says so.

**The three stops** hold whatever the switch says (`operator_changes.stop_reason`, decided from the change itself):
a change that deletes data, a change that touches keys or secrets, a deploy that already failed once (this change's,
or an earlier unattended one in the last 72 hours). The patterns are deliberately wide: an ordinary change that only
mentions a token or an environment variable also stops and waits for the owner.

Known limits, said plainly:
- The problem text can quote a client. It is framed as data, which is a prompt and only as good as a prompt. The real
  protection is the switch, the protected files and the three stops.
- The owner-tap repairs (rollback, flags, re-send) are NOT opened to the unattended path.
- Guards on spend: one request per problem per 24 h, `operator_autonomous_daily_runs` (default 6) a day, and his
  per-task budget.

## The production house (`core/production_house.py`)

ליאור produces on request from מאיה, יואב and אורי: `image`, `video`, `music`, `voice`, `avatar`.

- Images and video: the same `media_agent` functions as his own chat, on the client's own media connection.
- Music and narration: on uallak's own account, key `ELEVENLABS_MEDIA_KEY`, set once with
  `bash scripts/set_elevenlabs_media_key.sh` (hidden input, never printed). Without it those two kinds fail by name.
  A narration also needs the admin setting `media_narration_voice_id`.
- `source`: `generate` | `client_material` (a real file of the client's, never a generated one in its place) | `auto`.
- **Not built:** cutting, grading or retouching existing footage or photos. "From the client's material" means
  choosing the right real file and fitting it to the format.
- The music endpoint is written from the vendor's documentation and has not been called. Its answer names no charge;
  when none arrives the cost row says the price was not measured.
- Music and narration have no measured cost in advance, so the package check records `cost_not_known_in_advance`.

## Media in an article (`core/article_media.py`)

After the draft is created, אורי asks ליאור for the article's media. Per-client setting `article_media_max`
(default 1, 0 = text only, max 3). Each piece passes the package check; over the package = not made, the article goes
out as text and the result says so. The first image becomes the draft's featured image. Video and audio are made only
when a caller names them; they land in the site's media library and are **not placed inside the text** (not built).
A failure never fails the article.

## 2026-12-07: editing, media inside the article, faults from anywhere — NEVER RUN LIVE

- **ליאור edits the client's own files**: kinds `edit_video` / `edit_image` (docs/MEDIA-EDIT.md, which also lists what
  cannot be built with the tools we have and what each would take).
- **An article's media stands INSIDE the text** (`article_media.embed`): narration at the top, a video or an extra
  image after the opening section, music at the end, in the site's own block markup built from the id and address the
  site returned for the upload. One read and one write of the draft. No address from the site, or a write the site's
  quality gate refused = not placed, and the result says so (`placement_in_text`).
- **A fault anywhere reaches the operator** (`technical_escalation.fault`): every `agent_base.agent_alert` whose words
  say something broke, a failed section of the account snapshot (`client_state`), and any `/api/` route that died with
  an unhandled error (scheduler jobs included). Business notices are not his (`FAULT`, `NOT_HIS`); his own alerts never
  come back in; the same fault once a day; at most `FAULTS_PER_HOUR` an hour per instance. What he does with it is
  unchanged: queued, worked by `work-requests-sweep` within the daily cap, reported to the owner after.

**An alert that is not recognised is not dropped (2026-12-07, later the same day).** The word pattern only LABELS:
`fault` or `unclassified`. Both reach the operator; an unclassified one carries a note telling him to decide first
whether anything is broken, and is worked after the recognised faults. Only his own alerts and the audit trails stay
out, by SOURCE (`NOT_HIS`) - never by wording. Caps: `FAULTS_PER_HOUR` and `UNCLASSIFIED_PER_HOUR` per instance; what a
cap held back is printed with a count (and is in the alerts table like every alert). The daily cap on his runs is
unchanged, so on a noisy day unclassified alerts wait in the queue (last `QUEUE_MAX` kept).

**Three buckets, and the SOURCE decides (2026-12-07, `core/alert_kinds.py`).** `business` = a business event: its call
site wraps the line in `business(...)`, or its source is in `technical_escalation.BUSINESS_SOURCES`. It never enters
the operator's pipeline whatever words it contains (a client's failed card payment is a business event); it stays the
owner's, in the alerts table as before. `fault` = the call site wrapped it in `broken(...)` (a failure inside a
business flow: dropped leads, a brief-approval line that was not posted) or nothing was declared and the wording says
something broke. `unclassified` = nothing declared, not a business source, wording not recognised. A new alert that
is a business event must be wrapped at its call site - unwrapped, it is labelled by its wording. What entered his
queue and what his runs went to is counted per day by label (`counts()`, shown on `/admin/team/`).
Known gap: an alert raised with `master_agent.alert` directly (not through `agent_base.agent_alert`) never reaches
this pipeline at all, in any bucket - the PayPal webhook, the branding page's buying signals, governance and the
manager's promise tracker are raised that way.

**Two allowances, and the direct route (the owner, 2026-12-07).** The operator's `DAILY_RUNS_DEFAULT` (6, setting
`operator_autonomous_daily_runs`) runs a day are for FAULTS ONLY. An unclassified alert has its own
`UNCLASSIFIED_RUNS_DEFAULT` (2, setting `operator_unclassified_daily_runs`) and neither lends to the other; the entry
cap for unclassified is `UNCLASSIFIED_PER_HOUR` (3). The "known gap" above is closed: `master_agent.alert` hands every
alert to `technical_escalation.direct`, and everything on that route enters as UNCLASSIFIED, marked
`[direct:<source>]`, until a live day shows what it produces (one that came through `agent_alert` is not passed twice;
the audit trails and his own stay out). What a cap held back is stored per day (`held_fault`, `held_unclassified`,
written at most once a minute per instance) and shown on `/admin/team/` beside `queued_direct`.

### On the list (not done - the owner's order, 2026-12-07)

1. **Is six fault runs a day a ceiling we hit?** Do not change it; measure. After a week of live data on
   `/admin/team/` (`run_fault` per day, and sweeps skipped with "today's fault runs are used up"), report what a real
   day looks like. The system must work while the owner sleeps: a seventh fault that waits for tomorrow is found out
   from a client.
2. **Classify the direct route properly** once a live day shows what it produces (`queued_direct` and the
   `[direct:<source>]` lines in the requests list): business sources out, declared breakages as faults.
3. **Sweep every alert call site** (381 lines call an alert; about 25 were declared `business(...)` / `broken(...)`,
   found by search). An undeclared business alert is labelled by its wording and can reach the operator as a fault or
   unclassified - noise, not silence. Go through all of them once.

## 2026-12-12: a promise only with a request behind it; the operator's desk is visible

Client 27 asked the media agent for a theme song. He answered that he had no action for music, told the client "it is
in my hands now and I will come back with the answer", and nothing was being worked on.

- **The gap itself is closed**: the media agent has the client card `create_music` (`core/music_actions.py`), which runs
  `production_house.music` - the function the kind `lior/music` already ran for the other agents. The vendor call has
  not run live; the first click is its first call.
- **The promise is conditional.** `no_wall.open_gap` returns `opened: True` only when the request to the operator is
  proven open: the work request came back `waiting` (queued for his sweep) or `done` with `already_reported` (the same
  problem is already with him). Refused, failed, no record, or the owed answer could not be written -> `opened` is
  false, the item is stored `not_opened`, the client reads `no_wall.NOT_YET` (no promise), and the owner gets one alert
  saying nothing stands behind it. `support_agent._follow_up` closes the turn with `no_wall.closing`.
- **Why the owner saw only an alert**: a `capability_gap` alert is a list of what to build; it never enters the
  operator's queue (`BUSINESS_SOURCES`). Only the work request does. Whether client 27's request opened, was folded
  into an earlier one, or waited behind the daily cap is NOT known from the code - read it:
  `bash scripts/owed_answers.sh 27`.
- **The operator can look**: tools `requests_to_me` (requests addressed to him, his queue, owed answers),
  `my_history`, and `what_is_connected` (what each connected vendor key already does - names and set / not set only),
  which he must read before recommending any new vendor, account or payment.
- **The owner can look**: `/admin/operator/` -> "what he did, when and with whom" (`core/operator_history.py`,
  `GET /api/admin/operator/history`), filter: with the owner / with the agents / system alerts.
## 2026-12-12: repair history, and what each fix cost

`core/repair_history.py` (read only) answers one question per FAULT: when it appeared, who raised it, who handled it,
how long it sat, where it stands now, what the fix changed, and what it cost.

- **Where the owner sees it**: the tab "תיקונים" in every client's Control Room view (that client only, with the count
  of open ones on the tab), and the first wide card on `/admin/operator/` (every client; filter: open only / one client).
  Both are drawn by `dashboard/assets/repair-history.js` from `repair_history.view`.
- **What a case is**: a request addressed to the operator (from an agent, or an alert with no agent behind it); a code
  change the owner raised in his own chat with the operator; a client's question where NO request opened
  (`nothing_open` - shown as "nobody is handling this").
- **Times**: raised (the request's `at`), picked up (`result.started_at`, written by `technical_escalation._work`; for
  older rows the operator's reply to that request), closed. "Waited" = raised to picked up; an open case counts up to now.
- **What the fix changed**: the code change's title, description, files, pull request, who released it (the system or
  the owner's code), its error if it failed; with no code change, what he answered.
- **Cost**: `_work` runs inside `cost_action("repair", ref=request id)` and the agent's second answer to the client
  (`_close` -> `no_wall.settled`) inside `cost_action("repair_answer", ref=request id)`, so every cost row written on
  the way carries the request. The history sums them per request (USD; credits only when the owner set what a credit is
  worth). A fault worked before this existed shows the operator's own measurement of that run; a change the owner raised
  shows the proposing message only; nothing on record = "not measured", never zero, and left out of the total (counted
  beside it). Reading logs, the database and GitHub has no per-call price in our records: those appear as the list of
  tools he ran. NOT INCLUDED, said here so nobody assumes otherwise: the GitHub Actions run of the tests and the deploy,
  and Cloud Run compute - neither is metered per change anywhere in the system.
- **Not run live**: the labelling starts with the first fault worked after this deploy; earlier faults show the older
  basis or "not measured".