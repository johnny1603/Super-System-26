# One clock rule (2026-12-02)

Yoav answered the owner "18:14". It was UTC with nothing saying so. The bug is the missing label,
not UTC.

| | |
|---|---|
| Stored | Every time is UTC. |
| Shown | Every time names its zone. Never a bare hour. |
| The client | Reads their own zone (`clients.timezone`, default `Asia/Jerusalem`). |
| The admin | Reads Israel time and UTC, both labelled (the Google Ads card adds the browser's own zone). |
| An agent | Is handed times already in the client's zone and never leaves a bare hour in a reply. |

## Where it lives

- `core/clock.py` — the one place a stored time becomes text on the server: `stamp`, `admin_stamp`,
  `localize_tree` (an agent's data), `block` (`clock` in the agent's data), `label_bare_times`
  (the reply), `PROMPT_RULE`.
- `agents/support_agent.py` — `_model_data` localises the data of BOTH chat model calls (manager
  and specialists); `_reply_guards` → `_zone_labelled` labels a bare hour in every reply.
- `dashboard/assets/chat-time.js` — the browser's side for chat messages (unchanged).
- `dashboard/admin/connections/index.html` — `gaStamp` on the Google Ads card.

A machine without a zone database shows UTC and says UTC; it never guesses an offset.

## Scheduled jobs

Every job in `scripts/schedule_jobs.sh` is created with `--time-zone="Asia/Jerusalem"` (tested).
What is deployed is whatever the last run of that script created: check with
`bash scripts/schedule_jobs.sh --audit`.

The weekly summary used to go out at 18:05 on the client's Thursday, Friday or Saturday. Friday
18:05 is Shabbat most of the year and Saturday 18:05 is Shabbat from spring to autumn. Now
(`governance.SYNC_HOURS`): Thursday 18:00, Friday 09:00, Saturday 21:00; the job ticks at 09:05,
18:05 and 21:05. **The script must be re-run for the 21:05 tick to exist.**

## Known open item: erev chag

Logged 2026-12-02 by the owner's decision, not solved. The weekly summary knows Shabbat only by the
weekday. A holiday eve that is not a Friday, and a holiday itself, are not handled: a client whose
day is Thursday still gets the 18:00 summary when that evening is erev chag or chag.
`core/israel_calendar.day_info` already knows the day (the morning briefing uses it); the summary
does not read it yet.

## Not done

Only the chat replies, the agents' data and the Google Ads admin card were brought under the rule
in this round. Other admin and client pages that print a time were not swept.

`tests/test_clock.py`.
