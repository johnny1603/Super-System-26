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

## When it runs

- **Before the targets.** `organic_plan.build_state` raises `audit_first` and the plan's card answers with one
  calm line while an audit CAN run for the client and has not. Where it cannot run (connector off, no site) the
  plan continues as before, judgment-based and labelled so.
- **The first audit is the owner's** until the admin setting `seo_audit_auto_start` is on:
  `bash scripts/seo_audit_run.sh CLIENT_ID`.
- **Re-runs**: job `seo-audit-rerun` (03:40 daily) re-runs ONE audit older than 30 days (monthly), only for a client that
  already has one. Each run adds a snapshot (26 kept) and the client sees movement per phrase; movement is
  claimed only between two real readings.

## Limits worth knowing

- One run lives in one request (`TIME_BUDGET_SECONDS` 240); what did not fit is `not_run`.
- `POSITION_DEPTH` is 100 (the owner, 2026-12-03): a site that moves from 80 to 25 shows as movement. Beyond
  100 it is "not found in the first 100 results".
- The crawl covers the listed pages, not the whole site; it says so.
- The link gap compares the 100 strongest linking sites of each domain.
- The list of sites to approach is given to the website specialist; it does not create outreach rows by
  itself (the outreach flow needs an address from the business's own site and the client's approval per e-mail).
- A sample of the client's view from fixture data: `python -I -B tests/test_seo_audit.py --show out.html`.
