# The SEO audit

Status (2026-12-03): written and tested without the network. **It has not run for any client.** It needs the
paid data connector on (docs/DATAFORSEO.md), which is off.

The audit is the product; `scripts/dataforseo_probe.sh` is a plumbing test and stays one. The audit's only
input is the client id — `seo_audit.run(client_id)`. No client-facing step asks anyone for a keyword, a domain
or a competitor.

## The six parts (`core/seo_audit.py`)

| Part | From | Source |
|---|---|---|
| Phrases | the agreed target phrases + phrases the site ALREADY appears for (up to 6) + phrases derived from what we know of the business | the paid connector (which phrases), one model call; volumes: Google Keyword Planner for Hebrew |
| Positions | every phrase, live, Israel | the paid connector, search results |
| Page one | who occupies the first page across the phrases, beside who the client named | the same reads, no extra call |
| Technical | up to 10 pages crawled, robots + sitemap read from the site, mobile speed | the paid connector, the site itself, PageSpeed Insights |
| Links | the site's own profile; who links to page-one occupants and not to it | the paid connector |
| Strategy | winnable phrases in order, phrases not worth chasing, a dated abandon condition, a time estimate | one model call over the measured figures |

Real impressions, clicks and indexation are Search Console's. Until it is connected those lines say "not
connected yet" and nothing is estimated.

## Every figure has a state

`measured` (with its source and the moment it was read) · `no_data` · `not_sent` (our own spend ceiling) ·
`refused` (the vendor's or Google's own words, verbatim) · `not_connected` · `not_run` · `error`.
A value exists only when the state is `measured`. A phrase the site was not found for is `not_ranking`
within `POSITION_DEPTH` results — never a position.

A search result whose real address did not come back (Google's redirect link, unresolved — docs/DATAFORSEO.md)
is nobody's: not the client's, not a competitor's, not Google's. A phrase where the site was not found AND some
results were unreadable is "cannot be determined", not "not found"; the first-page count says how many rows it
left out.

The technical part reports, beside the crawl's own checks: a page with no structured data (the crawl's
`has_micromarkup` false) and a page missing from the sitemap — judged against the sitemap WE read from the site,
and only when that sitemap was read whole (a one-page crawl does not read the site's sitemap, so its own
`from_sitemap` flag is not used).

## The strategy

Already ranking is a first-class case. Each winnable phrase carries its kind of work, taken from the MEASURED
position and not from the model: `hold` (first), `move_up` (found, with its position), `enter` (not found).
The client reads it beside the phrase.


Refused without an abandon condition that carries a real date (after today, within 180 days): the audit is
stored without a strategy, the owner is alerted, the client reads "not written yet". Only audited phrases are
kept; a promise is dropped. The time estimate is stored twice: `internal.months` and `committed_months`
(= internal × 1.15, rounded up to the half month). The client view, the page and the specialist's chat data
carry the committed one only.

## What the client reads

`client_view()` builds everything on the server in the client's language (5 languages), plain words, no vendor
names; each measured block carries its source and its time in the client's zone. It is shown in the organic
box of the dashboard (`GET /api/client/seo-audit`) and as a page (`/api/client/seo-audit/view`, script-less
sandbox). The website specialist gets the same view in his chat data (`payload["seo_audit"]`) — no other
agent does. New terms are rows in `core/client_speech.py` (serp, backlink, meta_description, canonical,
sitemap, robots_file, indexation).

## Two stages (the owner, 2026-12-03)

Nobody waits for an audit, and a live position read 100 results deep took 33 s a phrase. So:

1. **Send** (`start`, seconds): derive the phrases, read their volumes, post one position read per phrase to the
   vendor's queue (billed at posting, behind the daily ceiling), keep the audit *in flight* under
   `seo_audit_pending:<client>`.
2. **Collect and finish** (`collect`): the scheduler job `seo-audit-collect` looks every **5 minutes** (a free
   look per read still missing; what came back is kept). When every read is in, the finishing stage runs in
   that request — page one, the crawl, the links, the strategy — and the audit is stored whole. At most one
   audit is finished per call.

**The bound.** `COLLECT_BOUND_MINUTES` = 180: this long after sending, the audit is finished with what came
back. A read the vendor still called waiting is "not checked in this run"; a read it said anything else about
carries its own words. The owner sees the bound and what it closed (`run_facts`, `scripts/seo_audit_run.sh`);
the client does not. A finishing stage that fails twice is dropped with an alert and nothing changes for the
client.

**The client never meets an audit in flight.** The client's view, the dashboard box and the specialist's chat
data read the last FINISHED audit only. A first audit in flight = no report yet (the box is not shown, the
organic plan answers with its one calm line); a re-run in flight = the previous report, whole.

**What the client is told.** Two lines in the website specialist's chat, and nothing between them: once when
a FIRST audit is sent (it started, it takes time — no number, no progress, never repeated), and once when a
report is there to read (ready, or updated after a re-run). A re-run says nothing at sending: the client
already holds a whole report. An audit that was dropped says nothing to the client; the owner is alerted.

**The line at sending is a promise, and it is watched.** It is recorded in `core/manager_initiative`
(`promise_made`, topic `seo_audit_report`) — the same store and the same minute tick that watch the account
manager's price promise — and closed when the report line reaches the chat (`promise_kept`). If nothing reached
the client within **24 hours** of that line (`TOLD_PROMISE_HOURS`), the owner gets PROMISE NOT KEPT, once, in
the words a broken price promise gets. The client is not told anything failed.

## When it runs

- **Before the targets.** `organic_plan.build_state` raises `audit_first` and the plan's card answers with one
  calm line while an audit CAN run for the client and none is finished. Where it cannot run (connector off, no
  site) the plan continues as before, judgment-based and labelled so.
- **The first audit is the owner's** until the admin setting `seo_audit_auto_start` is on:
  `bash scripts/seo_audit_run.sh CLIENT_ID` (sends, then looks once a minute; `collect` = one more look).
- **Re-runs**: job `seo-audit-rerun` (03:40 daily) sends the re-run of ONE audit older than 30 days (monthly),
  only for a client that already has one and has none in flight. Each finished run adds a snapshot (26 kept)
  and the client sees movement per phrase; movement is claimed only between two real readings.

## Limits worth knowing

- The finishing stage lives in one request (`TIME_BUDGET_SECONDS` 240); a page it did not get to is `not_run`.
- The queue has not been seen live yet; its price and wait are the vendor's documented ones until the probe's
  `queue` step measures them.
- `POSITION_DEPTH` is 100 (the owner, 2026-12-03): a site that moves from 80 to 25 shows as movement. Beyond
  100 it is "not found in the first 100 results".
- The crawl covers the listed pages, not the whole site; it says so.
- The link gap compares the 100 strongest linking sites of each domain.
- The list of sites to approach is given to the website specialist; it does not create outreach rows by
  itself (the outreach flow needs an address from the business's own site and the client's approval per e-mail).
- A sample of the client's view from fixture data: `python -I -B tests/test_seo_audit.py --show out.html`.

## Measured for the redesigned report (the owner, 2026-12-04)

Before the client's report is rebuilt, the audit measures everything it will show. All of it is STORED beside the six
parts and read by NO client view yet (a test fails if a client view starts to carry it). Nothing below has run live.

| Stored | What | Source | Paid |
|---|---|---|---|
| `phrases.rows[].monthly` | the last twelve months, month by month, oldest first | Keyword Planner, the same call as the average | no fee |
| `phrases.rows[].paid_click` | the paid click price range `{low, high, currency}` — only when the account reports in shekels; never converted | Keyword Planner, the same call | no fee |
| `site_crawl` | the whole site up to the page cap: pages no other page links to, click depth, internal links in/out per page, broken internal links | the paid data source's site crawl | per crawled page |
| `technical.speed_pages` | mobile speed of the home page + up to 5 landing pages: score, LCP, CLS (lab), INP and the other real-visitor metrics when they exist | Google's PageSpeed Insights | no fee |
| `above` | every domain standing above the site across the audited phrases, with the count of phrases; platforms listed, marked not comparable | the position reads already collected | nothing more |
| `backlinks.ranking_above` | links and linking sites of the 5 strongest comparable domains | the paid data source, two requests for all five | yes |
| `backlinks.gap` | up to 30 sites that link to those domains and not to the client, each with `quality` (the source's rank and spam score, as given) | the paid data source | yes |

Rules that hold for all of it:

- Every record carries `source`, `at` and `at_israel` (`stamp_israel` runs once over the finished audit). A machine
  with no zone database stores `at_israel: ""` — never UTC under Israel's name.
- Not measured is stored as not measured, with the reason: `not_sent` (our ceiling), `refused` (their words),
  `no_data` (asked, nothing came back), `not_run`. A crawl that returned no click depth is `no_data`, never 0.
- The page cap is the client setting `seo_audit_crawl_max_pages` (300; 10–600). It is also the crawl's spending cap.
  A site larger than the cap, or a crawl closed by the 180-minute bound, is stored `partial: true`.
- The crawl is posted in stage 1 with the position reads and read at the end; the audit waits for both. An audit
  sent before the crawl existed closes normally with `site_crawl.state: not_run`.
- Landing pages for speed: the pages the site ranks with (best position first), then the pages the site itself links
  to most.
- Platforms (`PLATFORMS`) stay visible in `above` and are never in the link comparison or the prospect list.
- The prospect list is for ONE approved approach per site. Nothing is sent from the audit and a link is never bought.
- Prospects are found by reading the linking sites of each domain and removing the client's own (read 1000 deep).
  The vendor's domain-intersection endpoint is NOT used: its documentation did not settle whether several targets
  mean "links to any" or "links to all".

### Where the phrases come from

Only the client's business: `agreed` (quarter goals, the approved organic plan, the phrases given in the sales chat),
`found` (phrases the client's OWN site already appears for) and `derived` (written from the client's file). The probe
stores no phrase anywhere; no test phrase can reach an audit. `scripts/seo_audit_status.sh` prints each phrase of the
current audit with its origin.

### The read-only status command

`bash scripts/seo_audit_status.sh CLIENT_ID` → `GET /api/admin/seo-audit/status/{id}` → `seo_audit.flight_status`.
It reads what is STORED: no call to the data source, nothing sent, nothing charged, nothing finished. In flight or
closed, the sent time (Israel), position reads collected / waiting / refused / not sent, what the vendor charged at
posting, the client's metered spend today, and — closed — the run time in minutes. In flight, the counts are as of
the scheduler's last look (`last_look_at`). `scripts/seo_audit_run.sh` is still the only command that SENDS.

### Added cost of one audit (listed prices, read 2026-12-04; not yet metered live)

| Call | Count | Listed |
|---|---|---|
| site crawl | up to 300 pages x $0.00015 | up to $0.045 |
| link totals of the domains above | 2 requests | about $0.04 |
| linking sites of 2 more compared domains (5, was 3) | 2 requests, 100 rows each | about $0.055 |
| the client's own linking sites read 1000 deep (was 100) | up to 900 more rows | up to $0.03 |
| PageSpeed Insights, Keyword Planner months and bids | — | no fee |

About $0.14–0.17 more per audit. The real figure is whatever the ledger meters; a crawl whose posting answer carries
no cost keeps the call's whole $0.10 reserve counted, so the ledger can only overstate it.

## The report in the approved design (the owner, 2026-12-05)

`core/organic_report` builds the DATA of the client's report from stored rows only (no vendor call, no model call, no
write) and decides what may be shown; `core/organic_report_page` draws it. The design file
`docs/design/organic-report-design.html` is the one visual source: the page takes the stylesheet, the scroll vine, the
vines around the three track cards, the four stage icons and the flowers FROM that file at run time.

- Built NEXT TO the old report. The client's route serves the designed page only when the admin setting
  `organic_report_design_enabled` is on (default off). The Performance card's button and the chat's take-me button
  both open `/api/client/seo-audit/view`, so they follow that one switch.
- Owner preview: `bash scripts/organic_report_preview.sh ID page [held]` (saves the page), or in a browser signed in
  to /admin: `/api/admin/organic-report/ID/preview?held=1&forecast=1`. `held=1` draws an audit that is HELD - a client
  never sees one.
- The four headline numbers, in the design's order, each only when measured: best decided position and its phrase,
  phrases on the first page, the home page's crawl score out of 10, linking sites.
- A position is drawn only when decided by agreeing reads; a single deep read is drawn as approximate in its own
  style; unstable / suspect = "measured in the next report"; the AI answer, images and video are notes, never positions.
- The forecast = measured monthly searches x the median click-through rate by position of the source the owner
  approved (`organic_report.CTR_SOURCE`: SE Ranking, May-August 2026, not an Israeli sample), position 3 / 2 / 1 =
  conservative / likely / optimistic. Which topics each horizon counts is OUR assumption (`forecast()` docstring).
  Always computed for the owner; drawn for a client only when the client setting `organic_report_forecast` is on.
- Stages: an icon and a time, no stage name. Only tasks the system can execute are listed; the rest go to the owner
  (`owner.cannot_execute`). A technical task is said in the page's own table, never in the plan's internal words.
- Uri's opening is BUILT IN CODE from the measured facts (`page.opening`); no model writes it yet.
- No script on the page. "Ask Uri" is a link to `/dashboard/?ask=website`, which opens his chat.
- fr / ar / ru copy is our own translation, not yet read by a native speaker.
