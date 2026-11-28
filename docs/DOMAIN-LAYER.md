# The domain layer — how the system learns a trade, in a place

Built 2026-11-28 (first slice). Not run live yet.

## Where it sits

| Layer | What it holds | Where |
|---|---|---|
| Craft | how social, paid search and SEO work | `knowledge/*-craft.md` |
| **Domain** | how a trade works in a country and a city | `core/domain_file.py` (app_settings `domain_file:<trade>\|<country>[\|<city>]`) |
| Business | this specific client | the brand brief (`core/brand_brief.py`) |

The method is the QUESTIONS, not the facts. `domain_file.QUESTIONS` is the fixed inquiry
structure, in reading order; the answers are per trade and place.

1. `restrictions` — what may not be promised or advertised (first on purpose)
2. `trigger` · 3. `decision_cycle` · 4. `who_decides` · 5. `repeat` (once, or again and again)
6. `vocabulary` · 7. `objections` · 8. `where_they_look` · 9. `proof` · 10. `seasonality`
11. `good_vs_bad_job` — a hypothesis only; the owner's real answer is in the brand brief
12. `price_range` — city level, **internal only**
13. `competitors` — city level, **answered by `core/competitor_research.py`**, never searched again here

## The pooling line (the owner's ruling — do not change without asking)

A domain file is read by every client in that trade and place. So:

- **Pools:** what public research or the trade generally could have taught us.
- **Stays with the client, always:** anything bought with that client's money, data or
  account — their search terms, conversion rates, spend, deals, creative, exclusions.
- **Performance never transfers.**
- **A word seen in one client's account** enters the shared file only when it recurs across
  **five or more clients** in the domain, or when a public source confirms it independently.
  The same law for owner-reported deals. Below that it belongs in a private per-client layer
  (not built yet).

### How the code enforces it

`domain_file.admit()` is the **only** function that writes a shared file. It accepts a line
under exactly three rules and records which one on the line:

| Rule | Condition, checked in `admit` | Stored as |
|---|---|---|
| `public_research` | the URL is one the web search itself returned | `observed` + the URL |
| `trade_general` | no evidence at all; no money figure; never the price question | `inferred` |
| `aggregate` | five or more DISTINCT client ids, counted in code; ids never stored | `observed` |

`core/domain_research.py` is the only caller. It is given a trade and a place and nothing
about any client (`cost_client_id` only names the cost row). Neither module may import
anything that reads a client's account.

**`tests/test_domain_pooling_wall.py` is the guarantee.** It fails when anything else calls
`admit`, when anything else touches the store, when either walled module gains an import
outside its allow-list, or when a rule loosens. If a change breaks it, the change is wrong.

## Confidence and decay

Every line: question, marking (`observed` / `inferred`), source, date, admitting rule.
Each question has its own expiry (`expires_days`: price 180, restrictions 180, vocabulary
730 …); a line past it is served marked `stale`. `coverage()` grades the file `thin` /
`partial` / `solid` from questions answered and lines with a public source, and that
sentence is the first thing an agent reads. `stated` lines do not exist in the shared file:
what an owner states is theirs.

## Scope: trade x place

Country-level questions are stored once per country and inherit down to every city.
City-level questions are stored per city and do not travel. A client with no city gets the
country file only.

## The client's key

`core/domain_key.py` (store `domain_key:<client_id>`, cleared with the client). One small
model call proposes trade + country + city, reusing an existing trade slug when one fits.
A proposed key is used by nothing. The owner approves or corrects it on
`/admin/connections/` → "שכבת התחום"; the approval runs the day-one research inside that
request. **Who approves is the setting `auto_approve_key`** (off) on the same card — no
code change to make it automatic. Clients with a brief and no key are proposed by the
intake sweep, two per sweep, with one owner alert each.

## Day one

One web-search pass (at most three searches) answers the questions. A file researched in the
last `REFRESH_DAYS` (90) for the same trade and place costs the next client no search.
A line whose URL the search did not return is kept only as `inferred`; a price without a
returned URL is dropped.

## Where agents read it

- `client_knowledge.profile()["trade_knowledge"]` — every chat persona; **no internal lines**.
- the Google strategy payload `trade_knowledge_internal` — includes the price lines, labelled
  as orientation never told to the client.

## Not built yet (later slices)

The private per-client domain layer; feeding from the search terms report and from
owner-reported won / lost deals; aggregates (the `aggregate` rule exists and has no caller);
deep research triggered by need; refresh of stale lines; a `benchmark` basis for
`campaign_presentation` from five-client aggregates.
