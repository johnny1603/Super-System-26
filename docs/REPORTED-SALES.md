# Sales that happen outside the system

Built 2026-12-01. Not run live yet.

In person, on WhatsApp, a returning customer. The owner tells the manager in one line and the
sale counts — as the business's revenue, never as our performance.

## Reporting

Chat action `report_sale` (`core/reported_sales_actions.py`), available to the client:
"נמכרה זוג ב-650" → ONE card with what was understood (how many, how much, when, the source
if one was said) → the reporter's click records it. The click is kept on purpose: a number
that enters revenue is confirmed by the person who said it.

**The source is asked once, by code.** The confirmation line carries the one question; the
model is told never to ask it. "No" needs nothing: the sale stays `unknown` and is not asked
about again. A named source goes through `set_sale_source`, attached to the newest sale still
waiting.

## Three states (`core/reported_sales.clean` decides, never the caller)

| State | When | Kept with it |
|---|---|---|
| `attributed` | evidence was given: a code, a tracked link, a call from an ad | the evidence |
| `self_reported` | somebody named a channel and we cannot verify it | who said it: `customer` or `owner` |
| `unknown` | nothing was said | — |

Nothing is inferred. The module imports nothing that knows what was posted or advertised.
When a source covers only some of a report's sales ("two sales, one from Instagram"), their
COUNT moves; their money moves only if it was said separately.

## Two numbers, never merged (`summary`, `view`)

- **Business revenue** — the store's own revenue (when there is a store) + every reported sale.
- **Attributed revenue** — only reported sales tied to a channel by evidence.
- The gap between them, on its own line.
- What customers said, beside the attributed figure, marked as their word, never added to it.
- The share of reported sales whose source is unknown.

Shown on the performance page (`performance._reported_sales`, 30 days).

## Never toward a target

`COUNTS_TOWARD_TARGETS = False`. The committed targets are read from measured counts in
`core/quarter_goals` and `core/target_inputs`; neither reads this store, and
`tests/test_reported_sales.py` fails if a target module starts to. This holds for every state,
including `attributed`: the evidence is typed by the reporter.

## Reducing the unknowns

From `MIN_SALES_FOR_TIP` (5) reported sales in 30 days with an unknown share of
`UNKNOWN_SHARE_TIP` (40%) or more, the owner is told ONCE, in the confirmation line, what fixes
it: asking at checkout, a code per channel, a dedicated landing page.

## Known gap: "asked once" is half code, half prompt

Recorded 2026-12-01 so it is not mistaken for a guarantee.

- **In code, tested:** the one question is put by the confirmation line (`confirmation`), once per
  sale; nothing in the code asks again, and "no" leaves the sale `unknown`.
- **Prompt only, NOT enforced and NOT tested against a model:** that the manager itself does not
  ask where the customer came from — before the card, after the "no", or in a later turn. The
  action's `does` text tells it not to ("NEVER ask where the customer came from", "propose
  NOTHING"). A model that ignores that would ask a second time and no test would fail.
- **What closing it takes:** a guard on the manager's reply (in the turn after a sale is recorded
  or declined, a reply that asks about the source is rewritten), plus a test that runs it. Not built.

Store: app_settings `reported_sales:{client_id}`, cleared with the client.
