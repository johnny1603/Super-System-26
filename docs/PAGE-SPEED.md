# Page speed: how long the real data takes (2026-12-05)

The client pages draw their shell fast and the data arrives late. This file says what is MEASURED, what was changed
after reading the code, and what is still unknown.

## 1. Measuring (core/request_timing)

Every `/api/` request is timed on the server in one middleware. Kept per route, in the memory of the instance:
the last 200 warm durations, and separately the requests that arrived as the instance's first request or after 300
seconds without any request ("after idle"). Each answer also carries `Server-Timing: app;dur=<ms>` (visible in the
browser's network panel). Route templates and durations only: no client id, no address, no body.

The event loop is watched too. A handler written `async def` that does blocking work stops the instance from even
starting other requests, and that wait happens before a request's own time begins. A sampler measures how late a
250 ms sleep wakes while a request is in flight.

The owner's table:

    bash scripts/page_speed_report.sh reset     # empty the table
    # open each client page 5 times (reload between)
    bash scripts/page_speed_report.sh           # median, worst, after-idle, per page; pages ordered by use

After idle: leave the service 20 minutes without a request (the dashboard tab closed: an open tab pings
`/api/warmup/` every 240 s), open the page once, print.

Limits: one instance's memory (several instances = the one that answered); a new instance starts empty; the figure is
server time, not the network and not the browser's drawing.

## 2. What the code showed (read, not timed)

| Suspect | Found |
|---|---|
| Third-party call while the client waits | `/api/dashboard`: the payment provider, two round trips (a new token, then the subscription), on every home load. `/api/client/billing`: four round trips (a new token before each of two reads), on every home load. `/api/client/performance`: every platform reader, each cached about an hour by its own reader, so the first view after the hour waited for all of them. |
| Independent work one after another | `performance.channel_statuses` read the channels in a loop. |
| The same data twice on one page | The subscription status was read by `/api/dashboard` and again by `/api/client/billing`, each buying its own token. |
| Blocking work on the event loop | `/api/dashboard`, `/api/client-chat/history`, `/api/client/suggestions` were `async def` with blocking reads (and, for the first, the payment provider): while one ran, no other request of ANY client started. |
| Model call on page load | `/api/client/login-moment`, `/api/client/feature-announcement`, `/api/client/connection-nudge`: at most one model call each, sent after the page drew, in their own thread; they do not hold the data requests. Not changed. |
| Database | Every session-gated request reads the `clients` row once in the session check and most read it again in the handler; `/api/dashboard` reads 100 activity rows. Not changed without the measurement (see 4). |

## 3. What changed

- `core/stored_read`: the last value with the time it was read, at once; ONE refresh behind it. Used for the
  subscription status and charges (15 min) and for the whole Performance page (2 min). No value yet on the instance =
  `not_measured` + a read running behind; the page asks again (every 4 s, 6 times at most). A failed refresh leaves
  the old value under its OLD time. Memory only, on purpose (no second copy of account figures at rest).
- The time is drawn beside every such value, in Israel time (`fmtIsrael`, `storedLine`): the next-billing tile, the
  billing block, the top of Performance. Charges that were not read say "not measured", never "no charges yet".
- The payment token is reused until it expires.
- One stored subscription read serves the home tile and the billing block.
- The channels of Performance are read at once (`core/parallel.gather`).
- The three blocking handlers are plain `def`.
- Flows that ACT on a subscription (upgrade, cancel, closure, admin) still read it live.

## 4. Not done, and why

- The double read of the `clients` row and the width of the activity read: no measurement yet says they matter, and
  the session check is the lock on a closed account. Decide from the table.
- No index was added: nothing can be seen of the production database from here. If the table shows a slow
  database-only request, the query to index is named by its route.
- Other `async def` routes with blocking reads exist outside the page-load path; the event-loop figure will say
  whether they hurt.
- Deploy flags are untouched (minimum instances, CPU allocation): the owner's decision, from the after-idle figures.

## 5. Request-based CPU and the background refresh

A refresh thread moves only while some request is in flight on the instance. The page that started it is several
requests and asks again every 4 s, so it normally finishes within the visit; if the client leaves at once it finishes
on the next request to the instance. The value's time always says how old it is.
