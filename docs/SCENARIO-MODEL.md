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

| Term | 1. the client's account (`history`) | 2. a named source (`market` = Google, Israel; `benchmark` = the US table) | 3. our assumption (`estimate`) |
|---|---|---|---|
| cost per click | spend / clicks of the last 30 days, from 100 clicks | `market`: Google Keyword Planner, Israel, Hebrew (low / middle / high top-of-page bid) | the ladder `CPC_LADDER_ILS` (8 / 12 / 20) |
| clicks that enquire | results / clicks, from 5 results | `core/ads_benchmarks` — **United States accounts**; the cautious row takes half | — |
| enquiries that close | — (`client`: the figure the client gave) | — | `CLOSE_LADDER` (10% / 20% / 30%) |

Order value, margin and budget are always `client`. They are recorded on the
`record_target_inputs` card (`order_value_ils`, `close_rate_pct` were added; neither gates a
target). While the order value, the margin or the budget is missing there is **no** scenario:
nothing is assumed in their place.

## The deal-value scale (`ads_benchmarks.DEAL_BANDS`)

The benchmark's 8.18% is an average over every kind of purchase. The share of clicks that enquire
is stepped down by the client's average deal value — a rule for any business, stored as data with
its reasoning:

| Average deal | Band | Share of the benchmark | Central rate |
|---|---|---|---|
| up to 500 ILS | `fast` | 1.0 | 8.18% |
| up to 3,000 ILS | `considered` | 0.6 | 4.91% |
| above | `high_value` | 0.35 | 2.86% |

The cautious scenario takes half the central rate. **The steps are our assumption** — no
publication gives them — and the basis line the client reads names the band ("עסקה בגודל הזה
נשקלת לאורך זמן, אז הנחנו שיעור נמוך יותר מהממוצע"). The client's own measured rate replaces all
of it from 5 results.

## The benchmark table (`core/ads_benchmarks.py`)

ONE source: WordStream by LocaliQ, Google Ads benchmarks, 2026 edition — 23 industries, search
campaigns, **US accounts in US dollars**. Recorded 2026-12-01 as the owner gave them; re-verify
by 2027-06-30 (`stale()`; a stale table says so in the text). Only the cells that were given
are stored. The dollar figures are never converted and never enter the chain: only the ratio
(clicks that become an enquiry) is used, and every use carries `MARKET_NOTE` — "an average of
accounts in the United States, not an Israeli market figure". A test fails on a second source.

## Keyword Planner

Whether Google answers Keyword Planner for us is not stated anywhere in the code; it is asked.
**Not confirmed by a live call yet** — the admin button "האם Keyword
Planner פתוח?" is the check, and nobody has seen Israeli Hebrew figures come back.

`for_client` now reads the market itself (`_planner` → `google_ads_agent.keyword_planner_figures`):
the seed phrases are what the client says it sells (`target_inputs.sells`, each comma-separated
item one phrase), Israel, Hebrew, through the client's OWN connected account. The phrase Google
priced is named in the text with its bid range, its monthly searches and the date, and the text
says a bid is not what is actually paid. Low bid = optimistic, the middle = central, high bid =
cautious. Two Google Ads operations a read; cached a day per client and phrase (an hour after an
empty answer).

**The sensitivity table stays only for what Keyword Planner cannot answer** — the cost per click
is then our exposed assumption again:
- no connected Google Ads account (so: every prospect before purchase), or no `sells` on record;
- an account that is not in shekels (bids come in the account's currency and are never converted);
- Google refused, or priced none of the client's own phrases.

**Never a phrase the client did not give.** Google is asked only about the client's own phrases
(`search_phrases`: the client writes however they like and the splitting is ours — any punctuation,
a line break, a bullet or a standalone "and / or" word separates items, a lead-in such as "we sell" is
dropped, each item at most 4 words; a word is never cut and a sentence is not trimmed into a phrase). When Google prices none of them the answer is `phrases_not_priced`, however many
other ideas came back priced: the client reads "לא קיבלנו הערכת מחיר לביטויים שלכם" and gets the
sensitivity table. When the recorded text holds no usable phrase (`phrases_unclear`) Google is not
asked at all and **the client is told nothing about format** (2026-12-02: teaching a client a comma
format is making them do our job). The cost per click is then simply our labelled assumption, and the
manager asks ONE question in conversation — "איזה שלושה דברים אנשים הכי מחפשים אצלכם?"
(`target_inputs.phrases_question`: in the manager's data for 30 minutes from its first appearance, then
not again for 30 days; the answer is recorded into `sells` with the commas written by the manager).
That the manager actually asks it, and asks once, is a PROMPT rule: the code only limits when the
question is offered.

## Before purchase: the break-even and the labelled table, nothing else

An explicit rule (`sales_truth.PRE_PURCHASE_SHOWS`, `scenario_model.before_purchase`), not a
consequence of what happens to be available: **no keyword research before the prospect connects
their own Google Ads account**, no market data, no full scenarios, no Google call, and no client's
account used as an instrument for someone else. `build(pre_purchase=True)` drops any history,
planner figures or target it is handed, and `problems` refuses a pre-purchase model that carries
market or account data.

The prospect reads: the break-even on their own four figures (budget, our fee, average deal,
margin), then the sensitivity table (8 / 12 / 20 ILS a click, our assumption, labelled), what the
rest of the table's arithmetic rests on, and that market data and the three scenarios arrive after
the account is connected.

The sales chat asks the two figures right after the budget (`average_order_value`, free text;
`margin_pct`, a choice with "I don't know"). A budget given as a range uses its upper end. One
figure missing = no block. **Open:** the prospect's order value and margin are not carried into
`target_inputs` when they become a client; they are asked again on the inputs card.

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
