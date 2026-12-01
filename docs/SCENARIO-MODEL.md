# The scenario model — the arithmetic, with every assumption visible

Built 2026-12-01. Not run for a live client yet.

A client with no history asks what the money will bring. The rules refuse a bare number
(governance §5, §9), so he got silence. `core/scenario_model.py` answers with the calculation:

    budget / cost per click -> clicks -> enquiries -> customers -> gross profit -> minus budget and fee

## What the client reads, in this order

1. **Break-even.** Arithmetic on the client's own four figures (order value, margin, budget,
   our fee). No benchmark, no assumption. Always first.
2. **What each number rests on** — one line per term, with its basis.
3. **Three scenarios** (cautious / central / optimistic), each with its assumptions in words
   beside the result. `render` refuses a model that does not carry all three.
4. **A sensitivity table** when the cost per click is only an assumption, and the sentence
   that the first two weeks of the campaign replace it with the client's real figure.
5. **"A scenario is not a target."** Targets still come only after the learning period.

## Where each term comes from (`basis.kind`, required on every term)

| Term | 1. the client's account (`history`) | 2. a named source (`benchmark`) | 3. our assumption (`estimate`) |
|---|---|---|---|
| cost per click | spend / clicks of the last 30 days, from 100 clicks | Google Keyword Planner, Israel (low / mid / high top-of-page bid) | the ladder `CPC_LADDER_ILS` (8 / 12 / 20) |
| clicks that enquire | results / clicks, from 5 results | `core/ads_benchmarks` — **United States accounts**; the cautious row takes half | — |
| enquiries that close | — (`client`: the figure the client gave) | — | `CLOSE_LADDER` (10% / 20% / 30%) |

Order value, margin and budget are always `client`. They are recorded on the
`record_target_inputs` card (`order_value_ils`, `close_rate_pct` were added; neither gates a
target). While the order value, the margin or the budget is missing there is **no** scenario:
nothing is assumed in their place.

## The benchmark table (`core/ads_benchmarks.py`)

ONE source: WordStream by LocaliQ, Google Ads benchmarks, 2026 edition — 23 industries, search
campaigns, **US accounts in US dollars**. Recorded 2026-12-01 as the owner gave them; re-verify
by 2027-06-30 (`stale()`; a stale table says so in the text). Only the cells that were given
are stored. The dollar figures are never converted and never enter the chain: only the ratio
(clicks that become an enquiry) is used, and every use carries `MARKET_NOTE` — "an average of
accounts in the United States, not an Israeli market figure". A test fails on a second source.

## Keyword Planner

`build(planner={"low_bid", "high_bid", "keyword", "at"})` makes the cost per click market data
and drops the sensitivity table. **Not wired to a live read yet:** whether the Cloud project has
Basic access is unknown until the admin button "האם Keyword Planner פתוח?" is pressed
(docs/ORGANIC-PLAN.md). Until then every client without history gets the sensitivity table.

## Where it appears

- the campaign card, under the four elements, on a month of that campaign's budget
  (`media_order_actions.display`);
- the Google page, strategy section (`google_page._scenario`), with or without a written strategy;
- the pre-purchase proposal (`sales_truth.scenario`): a structured block built in code. The
  guard still removes every model-written sentence with a bare number or a market norm, and a
  `scenario` field a model wrote is replaced or dropped. **The sales chat does not ask for the
  order value and the margin yet, so no proposal carries a scenario today.**

All text passes `core/client_speech` ("cost per click", never the abbreviation).
Tests: `tests/test_scenario_model.py`.
