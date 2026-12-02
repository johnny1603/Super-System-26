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

## Google's redirect links in search results (found live, 2026-12-03)

The owner's live probe returned every search result with `domain: google.com` and a
`google.com/goto?url=<token>` link: Google wraps result links in its own redirect, and the token cannot be
decoded. Positions and titles were real; who held each position was unreadable. Not a wrong field and not a
decodable URL — the links have to be resolved by the vendor.

- `serp_positions` resolves them (`unwrap`): ONE extra task per results page to the vendor's converter
  (`/appendix/goto_url_converter`, up to 100 links a task, documented price $0.001 a task, metered from its own
  `cost` like every call). The row's `url` and `domain` become the real page's.
- A link the converter could not resolve (or a resolution our ceiling stopped, or the vendor refused) leaves the
  row with `domain` None and `unresolved` = why. It is never reported as Google's page and never guessed.
- The results endpoint also documents a `resolve_goto_urls` request flag. It is NOT used: the vendor's docs say
  it adds up to 40 seconds to each live call, and an audit reads 20 phrases inside one request.
- Not yet seen live: the converter's answer (shape taken from the vendor's documentation). The next live probe
  run shows it — its results sample must carry real domains.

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
