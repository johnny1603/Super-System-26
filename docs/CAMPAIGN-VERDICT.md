# A campaign that did not prove itself: learning or negligence

Built 2026-12-01. Not run live yet.

We commit to a three-month account target (knowledge/client-governance.md §5). A campaign is a
tool for reaching it, and tools get replaced. So a stopped campaign is reported in one of two
ways, and **the code decides which** (`core/campaign_verdict.py`):

| | When | What the client reads |
|---|---|---|
| **Learning** | stopped within 14 days of the week that first showed it, having spent at most half the monthly advertising budget in that window | it did not prove itself; what the numbers taught; where the budget moves. No apology. |
| **Negligence** | past either limit | how long it ran and what went out; "we should have stopped it earlier"; an apology; our own rule |

## The line

- **Underperforming:** running, the account is measuring, and in the last 7 days it spent at least
  150 ILS with no counted result. An account that is not measuring is never judged here.
- **The window:** from the first day of the week that showed it until the day the campaign is no
  longer running.
- `LEARNING_MAX_DAYS = 14`, `LEARNING_MAX_SPEND_SHARE = 0.5` of the recorded monthly budget. With no
  budget on record only the days apply (`judge` says which limits were applied).
- The owner is alerted on day 10 (`WARN_AT_DAYS`), while it is still learning, and once more when
  a still-running campaign crosses the line.
- A campaign that starts bringing results is dropped from the watch and nothing is reported.

## Where it runs and where it shows

- `google_ads_agent.run_health_scan` calls `observe` daily, after the performance checks.
- The weekly summary prints `report` / `watching_line` under the campaign lines.
- Every agent's data carries `governance.campaign_verdicts`; the wiring rule tells the agent to
  speak by the kind and never to apologise for a test.

## Open

- **Google only.** Meta's scan does not know whether the account is measuring, so it is not judged.
- **Spend in the window is approximate**: accumulated from the daily scans' 7-day figures. The text
  says "about".
- **"Acted" means the campaign is no longer running**, whoever stopped it. A change of budget,
  audience or ad inside a running campaign is not seen as an action.
- **What it taught** is read from two numbers only (were there clicks or not). **Where the budget
  moves** is not known to the code: `note(client_id, key, moving_to)` stores it, and nothing in the
  dashboard calls it yet, so the report says the budget is not being spent and that we will show
  where it goes.
- The thresholds (14 days, half the budget, day 10) are ours; nobody has tuned them on a real account.
