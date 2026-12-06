# The client reports

The owner's ruling of 2026-12-07. Reports were being conflated. The architecture is FOUR separate reports, each with
one owner and one scope.

## The hard rule

**A channel report stays inside its channel and never pretends to be the business. Only the business report spans.**
The client must see at a glance which report he is reading and what it covers: every report's header carries its scope
line (`report_base.header(scope=)`).

Every report **reads the characterization** the way Uri's does (below). For the three that are not built yet, that is
not optional.

## The four

| # | Report | Owner | Scope | State |
|---|--------|-------|-------|-------|
| 1 | SEO report | אורי | The site and organic search only. The paid 500 NIS deliverable. | BUILT (`core/organic_report`, `core/organic_report_page`); on for client 27 only |
| 2 | Google Ads report | יואב | Paid Google only | RECORDED, not built |
| 3 | Social report | מאיה | TikTok and Meta | RECORDED, not built |
| 4 | Business report | ג'וני | Everything; produced at the end of the deep characterization | RECORDED, not built |

### 2. Google Ads report (יואב) - recorded, not built

At the same depth as Uri's organic report, never less. Built on real research, not on a list of campaign types:

- search demand in the client's field and in his area, with its seasonality;
- who is already advertising there and what angles they run;
- which campaign types actually suit THIS business and why the others do not;
- realistic cost expectations in the field, so the client understands what a budget buys;
- what must be in place before anything is launched (conversion tracking, a product feed, whatever applies).

The audiences come from the characterization exactly as they do for Uri: for a client whose strongest audience is
gift buyers, that means occasion-driven campaigns and the seasons around them, not generic product campaigns.
Keyword Planner is Yoav's tool and the research runs through it. Same honesty rules: every forecast framed as an
estimate, no promise of a result.

### 3. Social report (מאיה) - recorded, not built

TikTok and Meta, per the plan already written. Inside its channels only.

### 4. Business report (ג'וני) - recorded, not built

Produced at the end of the deep characterization, per the plan already written. The only report that spans
everything.

## The shared base: `core/report_base.py`

The four are documents of one company. They sit on one module so a fix is made once:

- the palette (bg `#141414`, text `#F2F0ED`, muted `#8C8780` / `#6E6A64`, cards `#1C1A18`, lines `#2A2724`, the uallak
  orange `#E8502A`, greens `#1C5A3A` / `#2F8F5B` / `#5FCF8A`), Assistant for body, Rubik for headings and numbers, the
  880 px measure;
- `header` (logo, measurement time, the scope line), `title`, `agent_intro` and `agent_closing` (portrait, orange
  edge, the "ask" button), `headline` (the row of numbers), `part` (the part divider), `card`, the table styling,
  `.src` source lines, `footer`;
- print and PDF: colours kept exactly, the motif's side column and buttons hidden, cards and rows never split, no
  animation; `prefers-reduced-motion` stops the bars;
- `page_headers` - one policy: no script, a sandbox without same-origin.

The base holds no copy (every word is the report's own five-language table) and **does not know any motif**.

### The motif is per report

A report hands its motif to `report_base.document` as `motif_css`, `motif_defs`, `motif_side`. The organic report's
motif is the climbing vine (organic growth over time), taken from `docs/design/organic-report-design.html` at run
time. The other three get their own in the same language when they are built - none is built now.
`tests/test_report_base.py` builds a report with no motif and fails if the base names the vine.

## The SEO report reads the characterization

The defect of 2026-12-07 (client 27): the characterization says the strongest audience is people buying gifts; the
report proposed only around literal product terms.

- `seo_method._business_inputs` reads the characterization (`interview_agent.captured_facts`, each field in the
  owner's words). Its lines are STATED lines (`characterization_lines`), beside the brief's `[stated]` lines: an
  audience they name is `stated_by_owner` and stands above every inferred one.
- The business prompt's rule C: the buyer is not always the user. An audience that buys for someone else carries
  `buys_for`, and its seeds are how the BUYER searches (occasion, recipient, the way it is asked for).
- `organic_report._audiences`: per audience, the measured phrases by kind (`BUYER_KINDS`: occasion, recipient, intent,
  need), with who they buy for and why. Measured phrases only; a hypothesis is still not shown.
- A stored research that did not read the characterization is said to the owner (`owner.hidden.characterization`).
  **The proposal half changes only after the research runs again and the reviewer signs it**:
  `bash scripts/seo_research.sh 27 run`.
- The measurement half (part A) is unchanged.

## The switch

- `organic_report_design_client_ids` (admin setting, default `27`): the designed page serves these clients instead of
  the old one. `organic_report_design_enabled` (default off) is everyone. The old renderer
  (`seo_audit.page_html`) stays behind both and is what any doubt falls back to.
- `organic_report_forecast_client_ids` (default `27`): the forecast (three ranges; an estimate, never a promise;
  CTR source SE Ranking medians May-Aug 2026: position 1 = 9.0%, 2 = 4.0%, 3 = 3.0%; conservative = position 3,
  likely = 2, optimistic = 1) is drawn for these clients; the per-client setting `organic_report_forecast` still works.
- The numbers inside the design file are leftovers of an old measurement. Nothing is read from the design file but
  its drawings and the motif's stylesheet; a page that still holds a `[slot]` is not served.
