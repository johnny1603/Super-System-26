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

WHAT THE REVIEWER DID NOT READ: Uri's opening sentence in the designed report. It is BUILT IN CODE
(`organic_report_page._opening`) from the measured facts of the page (`page.opening`: the strongest position, how many
more topics stand on the first page, the biggest gap) and fixed words in five languages. No model writes it, and it is
not a text the reviewer signs: the reviewer signs the audit the facts come from, not the sentence. Nobody should read
that sentence as reviewed prose. When a model writes it one day, it goes through the reviewer like every other text.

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

For the record (the owner's reading of the stored run; the comparison started 2026-12-04 22:59 Israel time, metered
0.0228 USD, three phrases, all three ways measured): WITH `resolve_poisoned_results`, the live read, the standard
queue and the high-priority queue agreed with each other and with the real page for all three phrases, and the vendor
marked 10 of 10 organic results as restored (`from_web`) for two of the three. This is ONE run of three phrases. It
shows the parameter repaired the pages that were seen wrong; it does not make any way of reading proven, and nothing
above is relaxed because of it.

The comparison's reads are background work (`serp_compare.start` answers at once with a run id, `work` does the
reads): that same run finished and stored everything while the script that started it read "HTTP 000" after minutes
of waiting. Every read now stores how long its call took (`seconds`), shown against our own cut-off for a live read
(`dataforseo_connector.LIVE_TIMEOUT_SECONDS`, 150 s). Whether 150 s is enough with both resolve parameters is NOT
KNOWN yet: no run has stored the times. The next run prints them.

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

### What is missing before it can be wired

As of 2026-12-05 the audit does NOT read Search Console: `audit["search_console"]` stays `not_connected` for every
client, connected or not, and `core/seo_audit.py` imports nothing that could read it (a test holds that). What exists
is the reader behind the Performance page (`core/search_console_service`, `rank_tracking.SearchConsoleProvider`), made
ready for a first live connection and NEVER RUN LIVE. Missing, in the order it would be built:

1. A live read that works. Nothing has run against a real property. Until one has, the shape of the answer (the case
   of the country code, how an anonymised query appears, what a property with no data returns) is the reference's
   word, not ours.
2. The audit's own window. The page reads 28 days ending three days ago from TODAY; the design above asks for the 28
   days ending three days before THE AUDIT. The reader takes an end date (`as_of`); the audit does not pass one.
3. One read per host. A client has ONE stored property (`client_accounts` row `search_console`). The design reads
   every host of the client that has a property (`seo_method.client_hosts`); a Domain property covers its subdomains,
   a platform address has none and must read "not measured". The storage and the choice for several properties do
   not exist.
4. The comparison itself: the thresholds above (30 impressions, the first ten against worse than 20, and the rest)
   are written nowhere in code, and nothing flags a phrase or keeps it out of "defend" / "quick win".
5. The reviewer's check ("the two sources disagree") in `core/seo_review`.
6. Phrases beyond the 1,000 rows a read returns. The page logs a full read; an audit phrase outside it would read as
   "no impressions", which is false. The audit needs a read filtered to its own phrases, not the top of the list.
7. The words: an average position is never shown as a position. The audit's client view has no row for it.
8. The owner's decision to wire it, after the first month of real data for one client has shown whether the
   thresholds hold.

## What "done" means

**An audit is done when** every part either holds a measured figure with source and time or says by name why it does
not; the client's hosts are known and none stands among the competitors; platforms are listed apart; and the reviewer
signed it.

**A strategy is done when** every topic has measured volume, one intent and one responsible page; every topic's arena
is measured or names the phrase to read; every action in the 90-day plan is marked by who can do it on this site; an
abandon condition with a date exists; and the reviewer signed it.

## The four starting points

The stages above assume a site: positions, a crawl, orders, links. A client with no site would get an empty report.
The method is whole only when it starts from where the client really is. `core/seo_newsite` decides that, from what
the system knows; the client is never handed a form.

| State | What it is | Decided from | What the method does |
|---|---|---|---|
| A | no site | the client said so (Uri's one question), or the package holds the new-site line and nothing is connected | the track below: the market is mapped and the site is planned |
| B | a site the system can write to | an active WordPress connection | the stages above, unchanged |
| C | a site the system cannot write to | a real fetch of the address answers, and there is no write connection (another platform, or WordPress not connected) | measured by the stages above; execution is an instruction document per page for whoever maintains the site, stored for the owner. Nothing is marked ours. Such a client can be offered a new site or a landing page: through the account manager only |
| D | a site that exists but is new | the stored audit (not a held one) decided positions and none is inside the first 30, or its crawl found no page | researched and planned as A, measured as B. The first audit after launch is the baseline |
| unknown | cannot be determined | no address anywhere and nobody said there is no site; or an address that could not be loaded (that is not "no site") | Uri asks ONE plain question in the chat: whether they have a site and what its address is |

- Absence is not evidence. "Nothing is connected" alone never makes a client "no site".
- A site with no audit is B or C with "newness: not measured". Not measured is not "new".
- The state is stored with its evidence and re-checked on every run; a client moves between states.
- The business type the method names (online store, service provider, local business that serves an area) is read
  from the client file and says what decided it: a connected store; an area the owner stated; or, with neither, a
  service provider marked `inferred`.
- "Whether pages are indexed" is not measured by anything the system reads today (see the Search Console design
  above). D is decided from positions and the crawl only.

### What changes in each stage for A and D

**The gate (before stage 2).** With no catalog and no orders the only source is the deep characterization: six
things IN THE OWNER'S OWN WORDS. One call reads the client file (the sales chat, the interview notes and fields, the
lines the owner stated in the brand brief) and must quote each field verbatim from a passage; a field whose quote does
not stand in the passage is dropped. A summary we wrote is not the owner's statement.

REQUIRED (the research does not start without them): what is sold, to whom, and the area served. For a business that
sells online, "ships to the whole country" or similar is a valid area.
HELPFUL (the research runs without them): the price range, what makes the business different, the competitors the
owner named. A missing one is listed in the output (`missing_from_owner`, with what its absence means), and it is
asked for later, in the client's next conversation with the account manager. With no named competitor, the comparable
competitors are the ones Uri finds in the arena reads.

WHO ASKS. The interview (`agents/interview_agent`) collects the six in conversation: one question at a time, each with
a concrete example the client can correct, never a form, in the client's language. Each answer is stored as a field
holding the owner's own words (code keeps a field only when its words stand in the client's message). For an existing
client the fields are filled from what the file already holds; what is missing is asked in the next conversation with
the manager (the same rule and the same storage in his chat), never in a new interview.

WHEN THE GATE STOPS THE RESEARCH Uri asks no form: he promises, and the ACCOUNT MANAGER opens the characterization
himself in the main chat (`manager_initiative.characterization_owed`, the same promise tracking as a price offer):
one question, in the client's day (08:00-21:00 Israel time). The owner is alerted when the manager did not come to
the client within 24 hours. A dry run records nothing and asks nobody.

THE BUSINESS TYPE IS NEVER INFERRED FROM ABSENCE. A connected store = online store; places the owner named = a local
business; neither = unknown, never "service provider". A dry run keeps the client's real business type: it ignores
only the site, its positions and its orders.

**1. Presence instead of asset.** What exists without a site, read only: the social profiles connected or named; ONE
live read of the business name (the same poisoned-results protection and plausibility check as every position read);
the marketplace, social and directory listings in that read; whether a business-profile block shows; whether an
address is held. Domain ownership is not looked up anywhere.

**2. Business.** From the characterization and the owner's stated lines only. A client with only a social presence:
it stands in the presence inventory and is evidence for audiences.

**3. Demand.** The same rules. Audiences the owner stated come first; the rest are hypotheses from the
characterization and from what the comparable competitors sell. For a business that serves an area the seeds are also
asked with every place the owner named, and the volume is stored per area. Not measured is never zero.

**4. Arena, read for a newcomer.** The leading phrase of each topic is read LIVE (at most 12 a run). Stored: the kinds
of result, the comparable sites, the top three with page type and link strength, whether a local results block
appears, a difficulty score 1-5 with its reasons, and ENTRY DIFFICULTY: can a new domain realistically reach the first
page for this topic within a year, with the reason (who holds it, how strong, how specific the phrase is). Link
strength that was not measured never makes a topic look winnable: without it the entry score is not allowed under 3.
The thresholds for strong and weak holders are OUR lines (`STRONG_LINKS`, `WEAK_LINKS`), not a measurement.

**What the competitors built.** The three comparable sites that stand on the most first pages are crawled, 50 pages
each at most (the cap is also the spending cap; a run may pass another). Read from it: their page types and
categories, and which of our topics each answers with a dedicated page. A GAP is a topic with measured demand that no
crawled competitor answers with a page of its own - within what was crawled, and it says so.

**The field picture.** Before the strategy Uri writes how this trade works in Google: how people look for a provider,
how they decide, the buying cycle, seasonality from the twelve monthly values, what kinds of content actually rank,
who the real players are and where they are weak, and anything the OWNER said one must be careful with. Every line is
marked `measured`, `stated_by_owner` or `uri_reading` and carries its evidence; a line with no evidence is not
written; Uri invents no rule of the trade. How old the competing sites are is not measured, and is not written.

**5. Strategy = a build plan.** One topic, one page. Every page: its type, the one topic it owns, its phrases with
volumes, a proposed address and title, the structured data it should carry, what is needed from the client. A topic
with no measured volume gets no page. Waves: the launch set (the specific, winnable topics: entry difficulty 1-2, the
biggest first), months 2 to 3, later (the big competitive topics, marked long-term). An internal linking skeleton.
Every item is marked from the capability inventory: needs the client's approval / the system cannot do it. Structured
data is "cannot": no function writes it.

**Sized to the package.** The strategy is built inside what the client pays for: what gets done in the first three
months with what is covered, in order; what stays out, said plainly; and what a larger investment would open, as the
three tracks. Uri describes a track and what it opens. He never states a price. When the package does not cover a
site, the build plan is marked "requires a site service" and the account manager offers it. Uri never promises a site.
The budget the client stated at intake sizes nothing a client sees: it is kept for the owner.

**Goals of a new site (enforced in code, `seo_newsite.check_goal`).** The company refunds management fees when agreed
goals are missed, so a new site may only be given these three-month goals: the launch set is live; its pages are
indexed; the business appears first for its own name; first appearances in search for the topics of the launch set; a
measured position inside the first 30 for a topic whose entry difficulty is 1-2. A goal that names a first-page
position for a topic with entry difficulty 3 or higher (or not measured) is rejected. The internal aim stays internal.

**6. Review.** The reviewer also fails: a position written for a client with no site; a goal the rule above forbids; a
planned page with no topic or no measured volume; a build item marked ours that the system cannot do; a site promised
to a client whose package does not cover one; local intent found and not reported; a field-picture line without
evidence; a strategy item outside the package presented as included; a price stated by Uri.

### The proposal a client with no site receives

Data layer only (`organic_report.proposal_view`); the designed page does not draw it yet. Part A is "the market
today": total monthly searches over the topics, who holds each topic, the gaps, the business's presence. Part B is the
proposal, in this order: your field in Google today; who buys and what they search for; who holds the field and where
the openings are; the site we will build, by waves, through the four stages; the strategy for the first three months
within your package and what we need from you; what we aim for in three months and what we look at beyond that; the
three tracks. The four headline numbers: total monthly searches, topics, comparable competitors, winnable openings.
It holds no position of the client and no forecast (never, until a first audit exists), and it exists for a client
only after the reviewer signed. A dry run is never a client's.

### The owner's dry run

`bash scripts/seo_research.sh ID run as_new` runs the track for a client AS IF it had no site: its site, its
positions and its orders are ignored, only the client file is read. The result is stored apart
(`seo_newsite_dry:<id>`), the client is told nothing, nothing is recorded anywhere else. It BUYS PAID READS whenever
the paid search connector is on (up to 18 paid calls, inside the ceilings); `run as_new free` buys none.

## How Uri answers a client with no site

RULES OF THE METHOD. NOT WIRED: Uri's prompts do not read this document until the owner says so.

- A client in state A or D who asks about organic is never offered a "status report" of a site that does not exist,
  and is never quoted a position.
- Uri says, in plain words, that the first step is mapping their market and planning the site, and starts the
  research. When the characterization is missing he starts nothing and asks no form: he promises that the account
  manager will go through the business with them.
- State unknown: he asks one plain question - whether they have a site and what its address is.
- He describes what a track opens and never names a price; price is the account manager's.
- He never promises a site to a client whose package does not cover one.
- A missed goal is said plainly with its number. What follows from it is the account manager's to say.

## The three-month cycle

For every client, with or without a site (`core/seo_cycle`). Goals already run three months from the day they are
agreed (`core/quarter_goals`); the cycle is built around that.

- **At the start:** the baseline (the first audit; for a client with no site the market picture and the build plan),
  the agreed goals of the period, and the directions watched beyond it - a direction is marked as a direction and is
  never a goal.
- **During:** the regular audits.
- **At the end, automatically:** the research runs again and the review compares the end with the start. It reports
  what moved in the client's positions and in the site; what changed in the field (new players, players that dropped,
  demand that rose or fell by a fifth or more, new kinds of result); what was done from the plan and what was not, and
  why (an item nobody reported on is "not reported", never assumed done); every agreed goal as met or missed with its
  measured number; and proposed goals for the next period. The goals agreed in `quarter_goals` are evaluated by that
  module's own rule: one record for a refund claim.
- The review is a report of its own, "what changed in three months". It is released only after the reviewer signs,
  and announced by Uri with the take-me button. The reviewer fails a review that leaves out a missed goal or states a
  missed goal without its number.
- The client's state (A, B, C, D) is checked again in the review; a client who started with no site moves to the
  regular track when the site ranks.
- A missed goal is stated plainly. No softening. A goal nobody could measure is "not measured" - never met.
  The refund rule is the company's, not Uri's.

The job `seo-cycle-review` (scripts/schedule_jobs.sh, 04:20 Israel time) calls `GET /api/seo-cycle/run-due`: one
client a night; the first night the research is run again, the next the review is built. It buys NO paid read: for a
client with no site the re-run is started with `paid=False`, so the arena, the link strength and the competitor
crawls of that review are "not measured" until the owner runs the track himself.
THE OWNER'S RULING (2026-12-05): a finished review is stored for the owner only. It is not released to the client
and not announced; he reads the first ones before any client sees one. No client route reads a review.

## Design, not built: the Google Business Profile

For a local business the profile matters more than a page (the table below). The system DETECTS and reports: local
intent (a local results block in the arena reads, or an area in the client file) and whether a business-profile block
shows in the brand-name read. The plan carries "create or claim the Google Business Profile" marked as something the
system cannot do. Nothing manages a profile.

What managing it would need, as Google's own page states it (read 2026-12-05; we have not applied and have verified
nothing beyond the page): https://developers.google.com/my-business/content/prereqs ("Prerequisites").

- A Google Account, a project in the Google Cloud Console, and a request for access to the APIs: the page says the
  request is submitted through the "GBP API contact form", choosing "Application for Basic API Access", with the
  project's number.
- The page lists as conditions for the request: managing "a Google Business Profile that is verified and active for
  60+ days" (the applicant's own or a client's), and "a website representing the business listed on the GBP".
- The page says a follow-up email is sent after the request is reviewed, and that approval shows in the project's
  quota for the APIs. It states no review time.
- For a client with no site this is a point to weigh: the page asks for a website representing the business.

What it would give: reading and keeping the profile's details current, posts, and the reviews in one place with the
rest of the client's presence. Whether each of these is open to us is not known until access exists.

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
in the chat; local results are DETECTED (the newcomer's arena read and the brand-name read) and nothing manages a
business profile; the whole "no site" track below has not run for a real client; Uri's prompts are not wired to it.
