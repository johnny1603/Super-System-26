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
8. a phrase that entered the audit because the site already appears for it, and came back as not in the results.

A failed review blocks release and alerts the owner with the reasons. A review that could not run is a failed review.

### 7. One question to the client

Uri presents the audiences in his ranked order, with the numbers, and asks whether this is who buys from them. One
question, not a form. What the client confirms is stored in the client file and is available to the other agents.

## The research rules (the owner, 2026-12-05, after the first run for a real client)

1. **Dropped means measured.** A candidate phrase is dropped only when Keyword Planner MEASURED its volume and it is
   below the threshold. A phrase that was not returned, whose call failed, or that our own daily ceiling stopped is
   "not measured": it stays a candidate, it is listed with what Keyword Planner did with it, and the next run asks
   for it again. Not measured is never treated as zero. Every seed and every known phrase is asked for by name.
2. **Known phrases enter the research.** Every phrase agreed with the client, and every phrase the audit holds as
   agreed or as found for the site, is a seed and stands in a topic. The core topic of the business can never
   disappear from the list; a known phrase with no measured volume keeps its topic, marked "not measured".
3. **What the owner stated outranks what Uri infers.** A fact the owner stated in the client file sets the rank and is
   shown as "stated by the owner", not as a hypothesis. Inferred audiences are ranked after it.
4. **The store's orders are not all the sales.** The business picture says which part of the sales it saw (orders on
   the site, sales the owner reported from outside it) and never ranks audiences as if the site's orders were the
   whole business. When the visible share is not known, the picture says so.
5. **Demand per audience is researched, not guessed once.** For each audience the seeds cover the occasions, the
   recipient, the intent and the need; Keyword Planner's ideas are pulled from them; what fits what the client sells
   is kept with the reason. An audience that ends with no phrase is reported as "no demand found" with what was
   tried - never silently emptied.
6. **A held audit is not truth.** When the stored audit is held, "defend" and "quick wins" are "not determined, the
   audit is held" - not zero - and every arena read is marked not measured. What that audit measured without a
   results read (the crawl, the page checks, the phrases' volumes) is still used, and said.
7. **The 90-day plan is real.** Every action names its topic and its target page. Weeks 1 to 5 hold the technical
   fixes the audit and the host check found, each marked by what the system can do on this site. An empty section
   says why. The internal goals are filled, or say what is missing to compute them.
8. **One host list** for the audit, the comparison and the research.

## What "position" means

**Position is the place among the organic results.** The first organic result is position 1 even when images, a
products strip or a video block stand above it on the page. The place among ALL the elements of the page is kept
beside it (`absolute`) and is never reported as the position.

When the client appears inside another element (images, products, video, a paid result) that is a separate note
beside the position (`in_other_elements`). It is never a position and never turns "not found" into "found".

One function decides where the client stands in a results page - `seo_audit.locate` - for the queued audit, the live
check and the owner's comparison alike, and it looks for every host of the client.

**The documented case, 2026-12-05. No way of reading is proven reliable. A single read of a phrase cannot be trusted.**

The owner's comparison read three phrases three ways at the same time (live, the standard queue, the high-priority
queue; started 2026-12-04 21:39 Israel time), each time for the same checked address the vendor reported
(google.co.il, Hebrew, Israel). He compared them with the real page, opened at that address in a clean private
browser session, not signed in.

- "נעל בעיצוב אישי": the same checked address at the same time returned TWO DIFFERENT PAGES. The standard queue
  returned instagram.com/shoetz_, shoetz.online, shin-se-kai.co.il at 3, tap-air.co.il at 4 - what a real user sees.
  The live read and the high-priority queue returned easy.co.il three times, reddit, nike, without the client.
- "ציור על נעליים": all three returned country subdomains of pinterest. The real page shows Israeli sites
  (shoetz.online, tap-air.co.il, shin-se-kai.co.il) and one pinterest result. All three were wrong.
- "נעלי אנימה": all three roughly agree: the client in the first three, its same-name host at 6 to 7. (The queued
  audit of 2026-12-04 had stored 54 for it.)

**The cause, by the vendor's support (2026-12-05): poisoned result pages.** Google answers automated requests with
normal-looking pages in which most of the organic results are replaced by unrelated ones. The vendor says this affects
roughly 20 to 30 percent of the pages it reads, since 2026-09-26. Its fix is the request parameter
`resolve_poisoned_results` (read in its documentation 2026-12-05: a boolean, default false; it adds the price of one
results page to the task; it cannot be used with udm=web or udm=14; restored organic results are marked `from_web` in
the result's `checks`). **The audit of 2026-12-04 and the comparison of that night were read WITHOUT it.** Since
2026-12-05 every position read sends it - live and queued, the audit and the comparison - and the mark is stored per
organic result where the vendor returns it. The vendor itself says a small share of pages stays poisoned after its
own retries: so the three reads, the decision by agreement and the plausibility check all stay.

So the problem is not live against queued. The vendor sometimes returns the real Israeli page and sometimes another
variant of it, whatever the way of reading. Reads that agree with each other can still both be wrong (the second
phrase).

What follows from it:
- EVERY PHRASE IS READ THREE TIMES, spread over the run and never back to back (`seo_audit.READS_PER_PHRASE`,
  `READ_GAP_MINUTES`). All three reads are stored.
- THE SHAPE OF AN AUDIT (the owner, 2026-12-05). The three deciding reads are ten results deep. Only a phrase they
  decide the client is NOT in the first ten for gets ONE deeper read: 100 deep in a client's first audit (the
  baseline), 30 deep in every later audit. A place found by that one read is stored and shown as "approximate, single
  read" (`state: approximate`, no `position`) and is never a decided position; it gives no movement. A deeper read
  that contradicts the three (it shows the client inside the first ten) changes nothing and is kept beside the row.
  An unstable phrase gets no deeper read.
- THE POSITION IS DECIDED FROM THE THREE (`seo_audit.decide`). When at least two reads show the same hosts in the first
  five organic places (as a set), the client's position is the median of the places those agreeing reads found it
  (of two, the worse one); when they agree and most of them did not find the client, it is "not found". When no two
  reads agree the phrase is UNSTABLE: no position is reported, the three reads are kept, and it appears in the owner's
  run report.
- THE PLAUSIBILITY CHECK (`seo_audit.suspect_reason`), on every single read, at no cost: a read is SUSPECT when most
  of its first organic results are different subdomains of one site, or when the phrase is written in Hebrew, Arabic
  or Cyrillic and most of the first organic titles hold no letter of that script. A suspect read gives no position
  and does NOT count toward agreement; it reaches the owner in the run report with its reason and its first hosts.
  The check catches the fault that was seen. It does not make a read that passes it true.
- This replaced the check that read two phrases both ways: agreement between two ways of reading proves nothing.
- An audit reads positions LIVE by default. The way is a setting (`seo_audit_position_mode`: live or queued). The depth of a
  live read (`seo_audit_live_depth`): the depth of that one deeper read - 100 in a client's first audit, 30 in every later
  one, unless the owner sets 10, 20, 30 or 100 for all (10 = no deeper read). Live stays the default; it is not proven better than the queue.
- Live reads are background work, stage by stage, under the same ceilings as every paid call. Each asks the vendor to
  resolve Google's wrapped links (`resolve_goto_urls`, verified in the vendor's documentation: a live parameter,
  default false, no charge, up to 40 seconds more); a link that stays wrapped is named by its displayed address, and
  the row says so.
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

## Design, not built: Search Console as an independent second source

Nothing below exists in the code. It is the design for the day a client connects Search Console.

What it gives that the results reads cannot: a position measured by the search engine itself, from real searches, for
the client's own pages. It is the only source that does not pass through the vendor.

What is read, per phrase of the audit: the average position, the impressions and the clicks of that exact query, for
searches from Israel, over the 28 days that end three days before the audit (the last days of the data are not yet
final). One read per host of the client that has a property: a host with no property (a platform address, say) is
"not measured" there, never zero.

Why the two numbers are not the same thing, and are never shown as one:
- ours is the place among the organic results at one moment, from one place, on a desktop, not signed in;
- theirs is an average over every search that showed the site: all devices, all places in the country, every day of
  the window, and it counts the place of the site's topmost result among everything on the page, not among the organic
  results only. A phrase with few impressions gives an average that means little.

So it is used as a CHECK on our read, never as a replacement for it, and both are stored with their source and time.

When a phrase is flagged (both figures shown to the owner, the phrase not used for "defend" / "quick win" until it is
read again):
- only phrases with at least 30 impressions in the window are compared at all; below that the phrase says "too few
  searches to compare";
- our read says the first ten and the average position is worse than 20, or the other way round;
- our read says "not in the results read" (N deep) and the average position is N or better;
- both are inside the first twenty and differ by more than 5 places; deeper than that, by more than 10;
- our read says the first ten and there were no impressions at all for a phrase with a measured search volume.
These thresholds are a first proposal: the first month of real data for one client decides whether they hold.

A read the plausibility check marked suspect is compared too: an average position for that phrase is then the only
figure shown, labelled as Search Console's, with its window.

What it changes in the audit: the reviewer gets one more check ("the two sources disagree" lists the phrase and both
figures); the three reads of every phrase stay, but they stop being the only cross-check: they
are three answers of ONE source. What it does not change: volumes stay Keyword Planner's; who else is on the page stays the
results read's, since Search Console knows only the client's own site.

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
