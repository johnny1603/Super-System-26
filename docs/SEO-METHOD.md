# How Uri works: the SEO method

This document is the single source of how the organic specialist (Uri) works, for any kind of business. The prompts
and the code (`core/seo_method.py`, `core/seo_audit.py`, `core/seo_review.py`) follow it. When they disagree, this
document wins and the code is fixed. The reviewer reads this file before it signs anything.

## Rules that stand in every stage

- Every figure carries its source and the time it was read, in Israel time. Not measured stays "not measured": never
  a zero, never an estimate in its place.
- Nothing is written for one client. Audiences, topics and phrases come from that client's own data.
- White hat only. A link is never bought or exchanged. A ranking or a date is never promised.
- Platforms (social, video, reference sites, marketplaces) are listed as what they are. They are never competitors.
- Every host of the client (main domain, platform or staging address, redirecting host) is the client. Never a competitor.
- Nothing is published or changed on a client's site by this work. Every change needs the client's approval.
- An audience is a hypothesis until the client confirms it. A hypothesis never reaches another agent.
- Proposed numeric goals and their internal buffer are for the owner only. No client view reads them.

## The stages, in order

A stage starts only when the one before it produced what is listed. A stage that could not produce it says so by name;
the work continues only where the missing part is not needed.

### 1. Know the asset

Produces:
- **Hosts**: every host that is the client's, each visited once: where it redirects, what canonical it declares.
  A host in the results that only carries the client's name is the client's only when that visit ties it to the main
  domain. A position is matched against EVERY host of the client. Pages showing under two hosts are a technical issue:
  which host ranks, and whether the other redirects or declares a canonical to the main domain.
- **Page inventory**: every indexable page from the full crawl, with its role (home, category, product, article, info)
  and the ONE topic it is responsible for. A topic read from the address rather than the title is marked so.
- **Cannibalisation**: two or more pages responsible for the same topic, listed as an issue.
- **What can be changed on this site**: the platform, and for each kind of change (titles, meta descriptions, headings,
  page content, new pages, schema markup, redirects, canonical tags, internal links, sitemap, image attributes) whether
  the system can make it today. One table in the code (`seo_method.CAPABILITIES`); an unknown platform = nothing.

### 2. Know the business

Reads: the catalogue and categories, product pages, the real orders as aggregates (what sold, when, order sizes, peak
days; never a customer's details), the client file, the brand brief, the connected channels.

Produces:
- A short business picture.
- Ranked audience hypotheses: who buys and why (for themselves or as a gift, occasions, communities and fandoms, repeat
  or bulk buyers, other patterns in the data). Each carries ONE line of evidence from the data. No evidence = not listed.

### 3. Know the demand

Per audience: the search intents and seed phrases beyond the product's name. Then Google Keyword Planner (Hebrew,
Israel) through the client's own account: ideas, monthly volume, the twelve monthly values, the paid click range.

Produces:
- Close variants that share a volume merged into one row.
- Phrases grouped into topics, each with one intent: buy, compare, learn, or find a specific brand.
- Candidates with no measured volume dropped, and listed as dropped.

### 4. Know the arena

For the leading phrase of each topic, the stored results page is read as a professional reads it:
- which kinds of result Google shows and which kind dominates;
- who the comparable sites are (platforms apart, subdomains of one site merged);
- for the top three comparable results: page type, approximate content depth, title pattern, link strength;
- a difficulty rating from 1 to 5 with its reasons in words. Only measured parts enter the score; what was not measured
  is said in the reasons.

Conclusion per topic: what type of page can win, and whether the client has one. A topic whose leading phrase the audit
did not read is "not measured" and names the phrase the next audit must read.

### 5. Strategy

- **Map**: one topic, one responsible page. The page that already ranks, else the existing page on that topic, else a
  new page of the type the arena points to.
- **Three groups**: defend (ranking 1 to 3), quick wins (4 to 20), new territory (everything else).
- **Priority**: value against effort: volume, buying intent, fit to what the client sells, divided by difficulty.
  Profitability enters only when known; when it is not, the priority says so.
- **First 90 days**, in order, each action marked: the system does it / needs the client's approval / the system
  cannot do it on this site (from stage 1).
- **Proposed 3-month goals**: internal, for the owner.

### 6. Review

Before an audit, a strategy or a report is marked ready for a client, a second agent that took no part in producing it
reads it against this document and asks: would a senior SEO sign this? It fails the work for at least:

1. a measurement that contradicts an earlier one;
2. the client's own host listed as a competitor;
3. a platform presented as a competitor;
4. a phrase with no measured volume;
5. duplicate variants;
6. a recommendation the system cannot execute on this site;
7. a figure without a source and an Israel-time timestamp;
8. a phrase that entered the audit because the site already appears for it, and came back as not in the results;
9. in an audit read through the queue: a phrase read both ways whose first five organic hosts differ.

A failed review blocks release and alerts the owner with the reasons. A review that could not run is a failed review.

### 7. One question to the client

Uri presents the audiences in his ranked order, with the numbers, and asks whether this is who buys from them. One
question, not a form. What the client confirms is stored in the client file and is available to the other agents.

## What "position" means

**Position is the place among the organic results.** The first organic result is position 1 even when images, a
products strip or a video block stand above it on the page. The place among ALL the elements of the page is kept
beside it (`absolute`) and is never reported as the position.

When the client appears inside another element (images, products, video, a paid result) that is a separate note
beside the position (`in_other_elements`). It is never a position and never turns "not found" into "found".

One function decides where the client stands in a results page - `seo_audit.locate` - for the queued audit, the live
check and the owner's comparison alike, and it looks for every host of the client.

**The documented case, 2026-12-05.** For the phrase "ציור על נעליים" the owner opened in his own browser the exact
address the vendor reported as checked (google.co.il, Hebrew, Israel, the same location parameter). The real page's
organic order was: shoetz.online, instagram.com, tap-air.co.il, shin-se-kai.co.il, pinterest.com (one result), with
an AI overview, an images strip and sponsored products on the page. The LIVE read had that structure and put the
client 4th among the organic results. The vendor's STANDARD QUEUE, for the same checked address and the same request
(google.co.il, he, location 2376, desktop), returned eight country subdomains of pinterest. So: on that day the
vendor's standard queue returned results that did not match the real page, and the live read did.

What follows from it:
- An audit reads positions LIVE by default. The way is a setting (`seo_audit_position_mode`: live or queued). The depth of a
  live read (`seo_audit_live_depth`): a client's first audit is the baseline and reads 100 deep, every later audit
  30 deep, unless the owner sets 10, 20, 30 or 100 for all. Queued does not become the default again until a queued
  way is shown to match the real page.
- Live reads are background work, stage by stage, under the same ceilings as every paid call. Each asks the vendor to
  resolve Google's wrapped links (`resolve_goto_urls`, verified in the vendor's documentation: a live parameter,
  default false, no charge, up to 40 seconds more); a link that stays wrapped is named by its displayed address, and
  the row says so.
- THE AGREEMENT CHECK: in every audit two phrases chosen at random are read both ways, ten deep. When the same hosts
  do not hold the first five organic places, the owner is told with both lists. An audit whose positions stand on the
  queued read fails the review for it; in live mode it is told and does not hold the audit.
- An audit read before the way of reading was recorded (every audit until 2026-12-05) is HELD, "measurement
  unreliable": no client is shown it and no agent quotes a position from it, until a new audit replaces it. Its
  positions are no baseline for movement.

How the results are read (the vendor's documentation and pricing page, read 2026-12-05):
- every read sends location Israel, language Hebrew, device desktop and the search-engine domain google.co.il, live
  and queued alike. Before that date device and domain were not sent: the documented default device is desktop, and
  the domain was the vendor's choice from location and language. The operating system is left to the default (Windows
  on desktop).
- a read deeper than ten results is billed per ten results. The documentation does not say how the deeper results are
  gathered or whether they carry the same localisation: until the controlled comparison (`core/serp_compare`) shows
  it, a position past the first page is read with that doubt.
- the audit reads the "regular" result form, which holds organic, paid and featured-snippet results only. Elements of
  other types are seen only by the comparison's "advanced" read.

A host of the client that stands above its main domain is the top technical issue: the first action of the 90-day
plan, marked "the system cannot do it" on a site where the system cannot create redirects.

## What "done" means

**An audit is done when** every part either holds a measured figure with source and time or says by name why it does
not; the client's hosts are known and none stands among the competitors; platforms are listed apart; and the reviewer
signed it.

**A strategy is done when** every topic has measured volume, one intent and one responsible page; every topic's arena
is measured or names the phrase to read; every action in the 90-day plan is marked by who can do it on this site; an
abandon condition with a date exists; and the reviewer signed it.

## Adjustments by business type

| | Online store | Service provider | Local business |
|---|---|---|---|
| Asset | products and categories are the money pages; cannibalisation between a category and a product is the common fault | service pages and case pages | one location page per real location, never per town served |
| Business | orders are the evidence: what sold, when, basket size | enquiries and the client file are the evidence; no order data | the same, plus where customers come from |
| Demand | buy intent first; occasions and recipients widen it | problem and comparison searches first | searches with a place name, only places the client really serves |
| Arena | marketplaces often hold the page: aim at category pages and narrower topics | articles and service pages | local results dominate: the business profile matters more than a page |
| Strategy | category pages before articles | one page per service before a blog | profile and reviews first; they are outside the site and outside what the system changes |

## What is not built yet

Said here so nobody reads the method as a description of what runs: content depth of competing pages is not measured;
result kinds beyond ordinary results are stored only from the next audit on; the question in stage 7 is not yet a card
in the chat; local-results reading for local businesses is not built.
