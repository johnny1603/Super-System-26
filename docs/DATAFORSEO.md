# DataForSEO — the paid SEO-data connector

Status (2026-12-03): **OFF for every client.** The code is written and tested without the network.
Nothing here has run against the vendor yet — the sandbox and live steps below are the owner's to run.

## What it is for

| Used for | Function (`core/dataforseo_connector`) |
|---|---|
| Live search-result positions | `serp_positions` |
| On-page crawl of one page | `page_check` |
| Competitor analysis (which phrases a domain ranks for) | `ranked_keywords` — returns no volume |
| Backlinks | `summary`, `referring_domains`, `link_gap` |

**Hebrew search volumes are NOT read here.** They stay with Google Keyword Planner, through the client's
own account (`organic_plan._planner_volumes`). `PLANNER_LANGUAGES = ("he",)` is the split:
`keyword_volumes` raises `WrongSource` for Hebrew, and `organic_plan.research_keywords` asks Keyword
Planner for Hebrew whether or not this connector is on — not first, and not as a fallback when Google
gives none. `tests/test_dataforseo.py` fails if that changes. Volumes in another language still read
here when the connector is on (as before).

## Google's redirect links, and why positions are read through the queue (2026-12-03)

Measured by the owner's live probe:

- A LIVE results read returns every row with `domain: google.com` and a `google.com/goto?url=<token>` link.
  Google wraps result links in its own redirect; the token cannot be decoded. Positions and titles are real,
  who holds each position is unreadable.
- A live read 100 results deep took **33 s** for one phrase (and $0.018). Twenty phrases cannot live in one request.
- The vendor's separate link converter did not answer 87 links within our own 60 s timeout. That was OUR
  disconnect (`TIMEOUT_SECONDS`), not the vendor refusing; nothing was billed for it. It is no longer called.

So the audit reads positions through **the vendor's queue** (`queue_positions` → `collect_positions`):

- a task is posted (`/serp/google/organic/task_post`, normal priority) and **billed at posting**, from the
  response's own `cost`; documented price $0.0006 per 10 results, so $0.006 a phrase at depth 100;
- at normal priority the queue resolves Google's redirect links itself, included in the price (vendor docs);
- the results are collected later with a free look (`/serp/google/organic/task_get/regular/<id>`); documented
  turnaround about 5 minutes on average, target 45 minutes; results are kept 30 days.

**2026-12-05: no way of reading is proven reliable, and one read of a phrase cannot be trusted.** The same checked
address at the same time returned different pages, whatever the way of reading (the documented case is in
docs/SEO-METHOD.md). Every phrase is now read three times, spread over the run, each read passes a plausibility
check, and the position is decided from the reads that agree. An audit now reads LIVE by default (`seo_audit_position_mode`), ten results deep, look by look
in the background. The wrapped links are handled by the request parameter `resolve_goto_urls` - verified in the
vendor's documentation before use: a boolean of the live endpoints, default false, no charge, "adds up to 40 seconds
to the turnaround time, with a maximum turnaround time of 260 seconds" (so a live read has its own 150 s disconnect).
It is NOT the separate link converter above, which stays gone. A link that still comes back wrapped is named by its
displayed address and the row says so. Not yet run live with the parameter.

**Poisoned result pages (2026-12-05).** Every results read sends `resolve_poisoned_results: true`
(`dataforseo_connector.RESOLVE_POISONED`, inside `_task("serp")`, so no read can go out without it). Verified in the
vendor's documentation before use: boolean, default false, "the cost of the task is increased by the price of one
SERP page", not usable with udm=web / udm=14. A restored organic result carries `from_web` in its `checks`; we store
it per result (`from_web`). The "regular" result form the audit reads documents no `checks`, so there the mark may
never arrive: a count of 0 restored does not say a page was clean. Not yet run live with the parameter.

THE RULE that does not change with the method (`mark_wrapped`): a row whose link is still Google's redirect
keeps its position and title and gets `url` None, `domain` None and `unresolved`. It is never reported as
Google's page and never guessed. A row with a real address takes its domain from that address.

Seen live (the owner's queue probe, 2026-12-03, one phrase 100 deep): ready within 915.9 s of posting (an
upper bound, looks 20 s apart), 86 rows, **0 without their real address**, $0.006 at posting. Not yet
measured: whether twenty phrases come back together or one behind the other — the first audit reports it
(`queue.last_returned_minutes`).

## Turning client work on

`bash scripts/dataforseo_switch.sh on` (and `off`, `status`). It sets the admin setting `dataforseo_enabled`;
with the login in Cloud Run that is the whole switch. It sends nothing and starts no audit.

## The spend ceiling (`core/dataforseo_budget`)

This is not a quota: the vendor spends a prepaid balance. So every paid call is checked **before** it
goes out, and the module **fails closed** (a ledger that cannot be read, or a counter that cannot be
written = the call is not sent).

| Guard | Value | Status |
|---|---|---|
| One client, a day | `PER_CLIENT_PER_DAY_USD` = $3.00 | the owner's (2026-12-03): fits one full audit; re-propose after measured prices |
| Everyone together, a day | `GLOBAL_PER_DAY_USD` = $10.00 | the owner's (2026-12-03): the guard against a loop; re-propose after measured prices |
| Balance alert | `BALANCE_ALERT_USD` = $25.00 | proposed |
| Held per call until its cost is known | `RESERVE_USD` = $0.10 | our allowance, not a price |
| Hard call bound behind the caps | 60 a client / 300 in all, a day | derived |

The meter was checked against the vendor's own account total on 2026-12-03: the `cost` fields of two probe
runs summed to $0.094772 and the account showed $0.0948. A call that got no answer keeps its $0.10 reserve
in that day's ledger (the ledger is per day, so it is gone with the day).

- A call past a cap raises `NotSent(reason)`. It is never worded or stored as the vendor refusing;
  the vendor's refusal is `Refused(code, said)`, verbatim.
- Money is metered from each response's own `cost` field. A call that got no answer keeps its reserve.
  A call that cost more than the reserve is counted in full and the owner is told.
- Ledger: app_settings `dataforseo_spend:<day>`; counters: api_call_counters `dataforseo` and
  `dataforseo:<client_id>` (deleted with the client); each cost also lands in `client_costs`.
- After a paid call, at most once an hour, the (unbilled) balance is read; one alert per drop below the line.

## The owner's check, in order (`scripts/dataforseo_probe.sh`)

```
bash scripts/dataforseo_probe.sh free                       # unbilled: Israel/Hebrew coverage + balance
bash scripts/dataforseo_probe.sh sandbox "KEYWORD" DOMAIN   # free, DUMMY data: proves the plumbing
bash scripts/dataforseo_probe.sh live "KEYWORD" DOMAIN      # real money: one call per endpoint (typed SPEND)
bash scripts/dataforseo_probe.sh queue "KEYWORD"            # real money: ONE queued task, 100 deep; prints price and measured wait
bash scripts/dataforseo_probe.sh report                     # everything stored + the audit estimate
```

Needs only the login in Cloud Run; the client-work switch `dataforseo_enabled` stays off throughout.
The sandbox is reachable only through this probe (`probe_call`), so dummy data cannot enter a client's
work. The audit estimate multiplies each endpoint's ONE measured live cost by `AUDIT_CALLS` (our own
assumption: 20 positions, 10 pages, 4 ranked-phrase reads, 4 backlink totals) and says "not measured"
while any live call is missing.

## Measured live (the owner's probe, 2026-12-03)

One call each, 10 results deep: results page $0.002 · one-page crawl $0.00015 · ranked phrases $0.0132 ·
link totals $0.024036. All four answered Ok.

## Not done

- The SEO audit (docs/SEO-AUDIT.md) is the one feature that calls `serp_positions`, `page_check` and
  `ranked_keywords`; it has not run for any client.
- `core/seo_report` skips its free authority score when this connector is on and puts nothing in its
  place — to settle before the switch is turned on.
- The `ranked_keywords` answer shape is written from the vendor's documentation pattern and is
  confirmed only by the sandbox run.

## The site crawl and the bulk link totals (2026-12-04 — from the vendor's documentation, NOT YET RUN LIVE)

| Kind | Path | Method | Charged |
|---|---|---|---|
| `crawl_post` | `/on_page/task_post` | POST | per crawled page (listed $0.00015, basic crawl) |
| `crawl_summary` | `/on_page/summary/{id}` | GET | no |
| `crawl_pages` | `/on_page/pages` | POST | no |
| `crawl_links` | `/on_page/links` | POST | no |
| `bulk_backlinks` | `/backlinks/bulk_backlinks/live` | POST | per request |
| `bulk_referring_domains` | `/backlinks/bulk_referring_domains/live` | POST | per request |

- The crawl is posted with `target`, `max_crawl_pages` and `respect_sitemap: true` — nothing that costs extra
  (no JavaScript, no resources, no browser rendering; a test fails if one of those names appears in the connector).
- `max_crawl_pages` is bounded by `CRAWL_PAGES_MAX` (600) so the whole crawl at the listed price fits the $0.10 one
  call reserves. An answer with no cost at posting keeps that reserve counted (`settle(..., None)`).
- `GET_KINDS` decides the HTTP method; `UNBILLED` decides whether a reserve is held. They are no longer the same list.
- Field names parsed (`click_depth`, `meta.inbound_links_count`, `meta.internal_links_count`,
  `checks.is_orphan_page`, `link_from` / `link_to` / `page_to_status_code`, `backlinks_spam_score`) were read from the
  documentation pages. A field that does not come back is stored as missing, never as zero — so a wrong name shows
  up as `no_data` on the first live run, not as a false clean site. Check the first live audit for exactly that.
- Not confirmed in the documentation: whether the posting answer's `cost` is the cap or the actual pages; the codes a
  crawl summary returns before the crawl starts; the exact filter example used for broken internal links.
