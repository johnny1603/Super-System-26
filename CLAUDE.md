# uallak / Super-System-26

AI-powered autonomous marketing agency for Israeli SMBs. A client goes through a sales chat
(`/chat/`), gets a proposal with 1-2 packages, pays via PayPal (Sandbox only for now), and gets
a session-gated client dashboard (`/dashboard`). Marketing execution agents (real Google/Meta/
TikTok campaign management) do not exist yet — today the system sells; it doesn't yet deliver.

## Critical environment facts (read before running anything)

- This dev machine has **no git, no gcloud, no usable Python** on PATH. Nothing can be run or
  tested locally. Commits happen in GitHub Desktop (user does it), gcloud runs in Cloud Shell
  (user does it). **Use the `deploy` skill before shipping anything.**
- Deployed on Cloud Run: service `super-system`, region `me-west1`, project
  `super-system-500410`. Repo: `johnny1603/Super-System-26` (private).
- The container filesystem (`data/`) is **ephemeral** — wiped every deploy/restart.

## Layout

- `core/api_server.py` — FastAPI app, ALL routes. **The root `/` static mount must stay the
  last registration in the file** or it swallows `/api/*` (caused a real outage once).
- `core/claude_json.py` — `safe_claude_json_call()`: the required helper for every LLM call
  that expects JSON (truncation-aware retry, fence stripping, `ClaudeJSONError`). An EMPTY
  completion (Haiku 5.5 thinks by default and can end a turn with thinking blocks only) is
  retried once on the same model, then once on `DEFAULT_MODEL`, logging stop_reason/usage/block
  types only; text is joined from ALL text blocks. MALFORMED JSON (2026-11-02): local repair (first
  complete object, trailing commas) -> ONE repair retry on the same model -> ONE call a tier up
  (`escalation_model`, per `model_routing.TIER_MODELS`; DEFAULT_MODEL counts as standard; skipped
  when `retry_empty=False` because `routed_turn` escalates itself) -> ClaudeJSONError.
  `json_retry=False` = no paid retry (the turn router, which falls back to `standard`).
  `tests/test_structured_output.py`.
  `claude_web_search_call()` is its TEXT-mode sibling for answers that need live web search
  (server-side web_search tool, pause_turn handling, per-search fee tracked in client_costs) —
  search + citations don't mix with strict JSON output, hence two paths. Used by the support
  chat's two-stage flow (JSON call gates → emits web_search_query → text call searches).
- `core/agent_base.py` — `log_step` / `timed_step` / `agent_alert`: standard logging+alerting.
- `core/client_journey.py` — the client's milestone track, **derived at read time** from
  rows that already exist (activity, accounts, leads, PayPal). There is deliberately no
  milestones table: a parallel tracker would drift from the activity log invisibly. Also
  owns the **package-derived connection checklist** (`required_connections` /
  `connection_status`) — the required integrations come from the purchased package's
  `recommended_services`, never a guess, and **fail closed** when the package can't be
  read. `note_connections_complete()` stamps the 90-day clock start once, permanently.
  Steps are **capabilities, never vendors**: ANY listed platform completes a step (avatar =
  Higgsfield since HeyGen was retired 2026-10-31), no service pulls in two steps. A connected provider that can't run yet
  stays `done` but `ready: False` with a `notices` line (`avatar_video.runnable_notice`) that
  the dashboard and agents (`client_state.connections.connected_not_ready`) say plainly.
  Guarded by `tests/test_avatar_capability_checklist.py`.
  See `HANDOFF-engagement-upgrade.md`.
- `core/package_services.py` — **what a client's package covers NOW** (2026-12-04, docs/PACKAGE-SERVICES.md):
  purchased + every upgrade since + the owner's edit. `client_journey._chosen_package` returns it, so every gate
  (organic, branding, the connection checklist) reads one answer. A new self-service tier must be in `TIER_GRANTS`
  (a test fails otherwise); an upgrade closed by hand enters through the admin card's "services in the package"
  (`client_services:<id>`). **`billing_exempt` is a billing exemption only — never use it to open a package gate.**
- `core/feature_catalog.py` — **the** list of what uallak offers a client today, one entry
  per capability. Two readers and no second copy: `interview_agent` renders it (filtered to
  the client's package) so the first-login conversation can actually explain the product,
  and feature-announcement targeting decides relevance from the same entries. **Shipping a
  client-facing capability means adding one dict here** — miss it and the interview keeps
  describing a product that no longer matches. The `access` field (`self_serve` / `manual` /
  `automatic`) is what stops a manual service like ManyChat being described as a button.
- `core/feature_announcements.py` + `engagement_agent.run_feature_announcement` — Johnny
  flags a shipped feature as ready; relevant clients are told **once each**, at their next
  login, in the owning persona's voice and in that persona's chat thread. Admin-triggered
  only, never automatic on a deploy. Needs `migrations/2026-08-08-feature-announcements.sql`;
  does nothing at all until it runs. See `HANDOFF-feature-announcements.md`.
- `core/client_knowledge.py` — **the** read of what we know about a client's BUSINESS
  (sales-chat answers minus financials, interview notes + competitors, cached-only
  competitor research up to 90 days old with its date, 90-day plan + cycle day, milestones,
  suggestion decisions). Fed to the concierge and every persona as `client_knowledge`.
  Read-only, no LLM/paid calls, no new storage; failed sources are left out silently. Keeps
  OUT: financial answers, contact details, `ads_goal_set` (internal), the SEO strategy.
  See `HANDOFF-client-knowledge.md`.
- `core/lead_tracking.client_sales_lead` — the ONE "which lead row is this client's"
  lookup. Skips in-chat upgrade quotes (they are `leads` rows too). Never query `leads` by
  client email/id directly.
- `agents/interview_agent.py` — the onboarding conversation that replaced the static tour,
  in two phases: `connection_nudge()` at first login while integrations are missing, then
  the deep interview **gated** on every required connection being live. Explains AND
  gathers (competitors with links above all), routes domain turns through
  `support_agent.PERSONAS`, runs inside the existing chat window. Captured facts land in
  `client_activity` and are read back through `core/competitor_research.py` — **never a new
  silo**; that module is already where all four agents get market context.
- `core/competitor_research.py` — the shared "look before you generate" step, used by the
  media, website and ads agents through three LENSES (`media` / `website` / `ads`). One
  cached `claude_web_search_call` per (client, lens) — 14/30/7-day TTLs — so four agents
  don't buy the same research four times. **`seo_agent` deliberately does NOT use it**
  (it is tool-first: real SEMrush/Ahrefs data beats a web search); the dependency runs the
  other way — this module reads seo_agent's cached research for real competitor domains at
  zero paid units. Standing rules in every lens prompt: never invent metrics, inform never
  copy, say plainly when nothing was findable. The **media** lens also returns `EXAMPLES:`
  — real links to content working in the niche, which media_agent sends to the CLIENT
  (`send_trend_examples`). Those URLs are verified in code against what the search tool
  actually returned and dropped when they can't be, because a fabricated link is a broken
  promise to a paying client; zero surviving examples means nothing is sent.
  Two sources ground the media lens and both stay active: web search, and **real YouTube
  videos** (`youtube_service.search_videos`, plain `YOUTUBE_DATA_API_KEY`, no OAuth —
  media lens only, ≤2 searches per uncached pass, sharing YouTube's 10,000 units/day
  quota with uploads). TikTok's and Meta's APIs remain own-account-only and cannot see
  other creators. **No source exposes view counts, follower counts or trending rank** —
  never frame this as trend analytics. See `HANDOFF-social-trend-research.md`.
- `agents/` — one file per agent. `agents/_template_agent.py` is the canonical structure;
  use the `new-agent` skill when creating or modifying agents.
- `agents/onboarding_agent.py` — the sales pipeline (`run_full_onboarding`) AND the `PRICING`
  dict, which is the **single source of truth for all business/pricing rules** (setup-fee
  floors, per-platform 350 NIS monthly fees, SEO tool tiers, automation tier, benefit
  months). Change business rules there and in its prompts, nowhere else.
  Organic SEO (changed 2026-10-18) is **one fixed-price package, `ORGANIC_MONTHLY_PRICE_NIS`
  (500)** — never derived from a budget. The sales chat no longer asks for an organic budget
  (it asks for target search phrases, `organic_target_phrases`), and there is no minimum or
  tier. The professional SEO tool is **included in that price** (one shared, owner-controlled
  uallak vendor account) — unlike every other external tool, which each client pays on their
  own account. **SEO vendors are never named in client-facing text** (`qa_agent_content`
  scrubs them as a last guard). Fixed proposal terms (third-party subscriptions, organic tool
  included, monthly content allowance) are i18n text in the chat and the report email, not
  LLM output.
- `core/performance.py` — the client "ביצועים" page AND `channel_statuses()`, the ONE
  resolver of each channel's status (not_in_plan / not_connected / connected_no_data / active /
  needs_attention) — reuse it for alerts, never re-derive. Never a fake zero. Paid windows
  (7/30/90 + previous) come from one daily-series call per platform
  (`get_daily_metrics` in the ads agents, 1h cache). Leads are `client_leads`, never `leads`.
  Organic rows come from `core/rank_tracking.py`: provider interface (`seo_pro` not
  implemented; `search_console` implemented behind `SEARCH_CONSOLE_ENABLED`, off — average
  position + clicks + impressions per target keyword, 28 days, 6 h cache), target
  keywords table PROPOSED in `migrations/2026-10-18-client-target-keywords.sql` (not applied),
  internal soft cap `TARGET_KEYWORDS_SOFT_CAP` alerts admin only.
  **Ready for a first live connection (2026-12-05, docs/GOOGLE-ROUND2.md §First live connection; NEVER RUN LIVE):**
  target phrases = the owner's table when it has rows, else what the CLIENT approved (`rank_tracking.approved_phrases`:
  agreed goals + the approved research set; a suggestion is never a target; no migration). Search Console reads Israel
  only, logs a full (1,000-row) read and the phrases with no exact-text query (`last_read`). A property is NEVER the
  first of several: `search_console_service.pick_site` (one Domain property covering the known domain, else one URL
  prefix, else the row is `pending` and the client picks on the card). Analytics: "Organic Search" alone is organic
  (Shopping / Video are their own lines); `site_traffic.build_organic` = its sessions and key events for 7/30/90 days
  against the previous period, drawn in the ORGANIC section; key events not configured = `not_configured`, a failed
  read = `unknown`, both None and never zero. Owner's read-out: `scripts/round2_first_read.sh ID`
  (`core/round2_first_read`, reads only). The audit still does NOT read Search Console (`not_connected`; what is
  missing: docs/SEO-METHOD.md). `tests/test_round2_first_live.py`.
  **The site's real search terms (2026-12-06):** `organic_table()["search_queries"]` = the top `TOP_QUERIES` (25) queries
  of the SAME 28-day Search Console read (term, impressions, clicks, average position), drawn beside the target table
  and independent of it (`SearchConsoleProvider.top_queries`, never a second read; a failed read = the key is absent,
  nothing drawn). They are what was searched, never targets, and make the organic card `active`.
- `core/secrets_vault.py` — **every per-client credential is encrypted at rest** (AES-256-GCM,
  key `SECRETS_ENCRYPTION_KEY`, bound to client_id+platform so a ciphertext can't decrypt for
  another client). Written ONLY via `client_agent.add_account`/`upsert_account` (plaintext
  column always blanked; no key → the write fails, never plaintext). Decrypted ONLY by
  `get_client_secret()` (agents' `_get_connection` readers call `hydrate()`, which goes
  through it). `get_accounts()` returns rows WITHOUT secrets — screens see at most
  `secret_last4`. Client-paid vendor jobs (Higgsfield, ElevenLabs) take their key via
  `use_vendor_key()`, which aborts + alerts when the same key belongs to another client
  (except owner keys shared only between internal/billing-exempt accounts, logged). Data
  migration: `scripts/encrypt_client_secrets.py` (dry-run default).
- `core/vendor_tools.py` — the client-paid creative tools (ElevenLabs, Higgsfield),
  **each its own connection**: own card (`toolCard-<tool>`), key, Connect (key checked with
  the vendor FIRST — a rejected key is never stored), Test, status (connected /
  connected_unverified / key_rejected / not_connected), Disconnect (only that tool's row), help
  entry and consent (likeness → the Higgsfield card, needed only for a character made from the
  client's own photo; voice cloning → ElevenLabs, optional). Never
  connect or disconnect them together again. Health lives in `app_settings`
  `creative_tools:<id>` (deletion clears it, the guard covers it). A feature missing a tool
  returns `missing_block()` (plain Hebrew naming exactly that tool + a button to only its card;
  chat card `connect_creative_tool`). **HeyGen is RETIRED (2026-10-31)**: `RETIRED_TOOLS` /
  `avatar_video.RETIRED_PROVIDERS`, `core/heygen_service.py` kept but unreachable, stored rows
  kept; nothing client-facing may reach it again (`tests/test_presenter_higgsfield.py`).
  `core/avatar_video.make_video` is the ONE presenter entry: Higgsfield, model
  `media_gen_service.PRESENTER_MODEL` (`wan2_7`: character image as `start_image` + the voice
  as `audio_references`, named only there); voice = `recording` (uploaded file as the audio
  track, no cloning consent) | `clone` (ElevenLabs TTS). **Clips are ≤ `MAX_CLIP_SECONDS` (15)
  — a longer text is refused with an offer to split, never cut; the card states the length.**
  The character and audio are public only during the render (`public_share.briefly_public`).
  **Gate:** internal (billing_exempt) clients only until a live run; env
  `PRESENTER_VIDEO_ALL_CLIENTS=1` opens it (and the chat cards' `internal_only`). Never run
  live yet. `core/voice_recordings.py` — the
  "הקלטות קול" card: raw-body upload (no multipart), format sniffed from bytes, Drive media
  folder `voice` is the one record (duration in appProperties), `client_state.voice` for agents.
  Nothing here has run against a live vendor; live test path for client 27 in
  `docs/CREATIVE-TOOLS.md` + `scripts/creative_tools_live_test.sh`.
  **Higgsfield auth (fixed 2026-11-22, client 27's 401 "Invalid credentials"):** `core/media_gen_service` sends
  `Authorization: Key KEY_ID:KEY_SECRET` to `https://api.higgsfield.ai` (their docs; "Bearer" is refused), the model
  in the URL (`higgsfield-ai/soul/standard`, `minimax/hailuo-2.3/standard/text-to-video`), polling the returned
  `status_url` (our base only). The header comes ONLY from the one value the client pasted: `normalize_key` cleans
  it on save AND read (quotes, prefix, id+secret on two lines → `id:secret`). No key of ours, no second field. The
  tile's check is a free status read (`_check_higgsfield`: 401 = rejected); a job's 401 → `key_rejected`, a job
  that ran → `connected`. Diagnosis without the key: `bash scripts/higgsfield_check.sh 27`. Old env names
  `MEDIA_API_BASE/MEDIA_IMAGE_MODEL/MEDIA_VIDEO_MODEL` are no longer read. `tests/test_higgsfield_auth.py`.
  **Two boxes since 2026-11-22 (card "יצירת חומרי מדיה ו-AI"):** Key ID + Key Secret (`key_id`/`key_secret` on
  `/api/client/tools/higgsfield/connect`), both required (`missing_key_id`/`missing_key_secret`), each cleaned by
  `media_gen_service.clean_part`, a combined paste split (`split_credential`); stored as ONE encrypted `id:secret`.
  Verified on save (`vendor_tools.TWO_PART`): ok → stored + health `id_hint` (first 4 of the ID, the only part
  the browser sees); rejected/unreachable → nothing stored. No `connected_unverified` for it: a row without
  `id_hint` (an old single value, client 27) is `needs_reconnect`, and `_generation_key` returns "" for a
  single-part key (no call). See docs/CREATIVE-TOOLS.md §11.
  **The post contract (2026-11-23, docs/POST-BRIEF.md):** a social POST goes through `produce_post` →
  `core/post_pipeline.submit` (never a chat card): knowledge/social-craft.md + the client's brand brief (core/brand_brief, database; docs/BRAND-BRIEF.md) loaded IN
  FULL by both agents (missing = `post_brief.ContextMissing`, a loud refusal — also on the old generation path),
  explicit `post_format` + reason, one `AssetBrief` per asset. `copy_headline`/`copy_body` are CONTEXT ONLY:
  `post_brief.assert_copy_free` fails the call if the prompt carries them or any Hebrew; text_slide is never sent
  to a model. The COPY waits in the Social tab (`social_queue` kind "post", never
  publishable); its approval starts production. Objections: 2 rounds then the manager. `tests/test_post_brief.py`.
  **Approval → production in the chat (2026-11-25, docs/POST-BRIEF.md §11-12):** every approval route goes through
  `post_pipeline.start(report=)` and returns `productions` (line + running card); the dashboard's `showProductionInChat`
  draws them in the producer's window at once. Never two runs (`running_card`); "אישרתי" → `chat_approval.already_running`;
  can't start → said with the reason (`start_failed`). The card's bar is DETERMINATE (`core/production_progress`: real
  steps, weights = measured medians, never backwards, step line, elapsed, estimate only when measured, frozen on failure).
  **Formats (2026-11-25, docs/SOCIAL-FORMATS.md):** `core/social_formats` is THE table of sizes, ratios, safe zones and
  carousel rules — a literal anywhere else in core/ or agents/ fails `tests/test_social_formats.py`. A post's ratio is
  derived from post_format (+ `placement: story`), never chosen by an agent; a vertical slide is laid out inside its
  safe box; generation asks 1080p, the result is measured, under 1080 px wide = alert + `low_resolution` on the card.
  **Text slides are DRAWN (2026-11-23, docs/SLIDE-RENDERER.md):** Pillow + raqm (libfribidi0 in the Dockerfile),
  bundled Rubik/Assistant (`assets/fonts`), RTL anchored right. The agent DESIGNS by writing a JSON spec
  (`knowledge/slide-spec.schema.json`, colours = roles from the brief's palette, core/brand_brief; neutral where none) — never code;
  `core/slide_renderer` fails (never clips) on overflow / overlap / headline words / contrast. A post's text slides =
  ONE `design` item in the Social tab (never publishable): critique → `media_agent.design_spec` revises the spec
  (≤3 checked attempts, no credits) → approve → `core/slide_templates` (versioned, critiques kept) + the slides to
  Drive as approved items. Chat: `design_slides`. Never an image model on this path. `tests/test_slide_renderer.py`.
  **Copy budget (2026-11-25, `core/copy_budget`):** the renderer's length limits, measured from the ACTIVE template with
  the real font, reach the copy stage (`slide_copy_budget` in the content personas' data), submit (one shortening
  round; `needs_room` = the agent says the idea needs more room), the approval card (per slide, before approval,
  never a block) and a failed render's line (slide + field + how much). `tests/test_copy_budget.py`.
  **UX pass 1 (§6 there):** vendor names are never client-facing (`client_label`,
  `scrub_vendor_names`; vendor named only inside the help guide), each tool card opens a
  guided flow with a "stuck" staff request, and an agent_actions spec with `slow` answers the
  click with a progress card that becomes the result (BackgroundTasks + poll). Guarded by
  `tests/test_ux_vision.py`.
- `core/ownership.py` — **client ownership & portability**: the dashboard view "החשבונות
  והנכסים שלי" (identity + our access + per-account disconnect, never any part of a key),
  "ייצוא הכל" (`/api/client/export-all`, one ZIP of existing formats), the Hebrew handover
  document, and the admin offboarding kit (handover first, then our access removed via
  `_disconnect_platform`; never deletes vendor data, never touches billing/status). WordPress
  disconnect deletes our own Application Password on the site. `tests/test_ownership.py` also
  holds the guard that no client route returns a decrypted secret. See `docs/OWNERSHIP.md`.
- `core/chat_uploads.py` — "+" / drag-drop upload from any chat window: 8 MiB chunks straight
  into a Drive resumable session (`drive_service.start_resumable/put_chunk/resumable_status`),
  no size limit of ours, type sniffed from the bytes, routed to videos/images/voice/documents,
  then the window's agent PROPOSES cards (YouTube / TikTok / voice clone / presenter from photos)
  by the real availability rules. An image → `create_presenter_from_photos` (avatar_agent's
  character path — one still image, own photo or an AI image media_agent made — client-approved,
  internal-only behind the presenter gate; its `prepare` answers a missing tool or likeness consent with the
  ONE `connect_creative_tool` card, and a package without "avatar" with the upgrade line; several
  uploads grow one card). Chat windows are resizable (CSS variables only). Picking from the
  client's Google Drive / Google Photos needs new OAuth scopes — a LATER verification round,
  deliberately not built. See `docs/CHAT-UPLOADS.md`.
- `core/client_deletion.py` — admin "מחיקת לקוח": preview → warnings → backup (no secrets) →
  typed name/id → `delete_client_full()`. Refuses internal (billing_exempt) and owner
  (`OWNER_EMAILS` + ADMIN_EMAIL/GMAIL_USER) accounts SERVER-side. Reuses
  `_disconnect_platform` for revokes; cost rows become anonymous monthly aggregates
  (`attribution='deleted_client'`) so totals don't move; resumable via the
  `app_settings` row `client_deletion:<id>`; the clients row goes LAST. Never touches
  external resources (site hosting, domains, Drive, ad accounts, PayPal) — it lists them.
  `delete_clients()` is the one engine (single delete = a chunk of one): lock per client →
  status `deleting` + marker → parallel revokes (5 s + 1 retry) BEFORE any connection row is
  deleted → batched statements per table → verification pass (re-delete + re-verify) → clients
  row last → id-only tombstone. The table list comes from the SCHEMA (`client_tables()`,
  PostgREST OpenAPI) plus `DATA_TABLES` as the known floor. `[client_delete_timing]` log
  lines carry ids + durations only.
- `core/google_data_purge.py` — the privacy policy's promise that **no Google-sourced data
  outlives a client**, for both ends: self-closure (`_offboard_client` → `end_of_client()` before
  the archive) and admin delete (`google_records` step + its verify). `archive_safe_export()` is
  what the Drive archive, the closure email and the admin pre-deletion backup carry: no Google Ads
  numbers, no Google account ids, no outbound messages, activity only from an ALLOWLIST
  (`ARCHIVE_ACTIVITY_AGENTS` / `ARCHIVE_ACTIVITY_ACTIONS`) — a new agent's rows stay out until
  added there. Also scrubs the two places with no client_id column: `weekly_reports`
  (report.clients[] + "<name>: ..." lines) and `alerts` (the "client {id}" convention; audit
  sources and alerts written after the run started stay). Leftovers block the clients-row delete.
  The Google Ads card's staff-access consent (`GOOGLE_ADS_STAFF_CONSENT`, required by
  `/api/oauth/google-ads/start`) is what the policy's human-access section rests on.
- `core/gtm_connection.py` — the Tag Manager card's truth: WHICH container is connected
  (name + GTM-XXXX; the client picks it after consent and can change it via
  `/api/gtm/containers` + `/api/gtm/select-container`, listed live through their own grant —
  no new consent, no new scope), whether the site's homepage loads that container
  (match / mismatch / no GTM / no site), and REAL token health from a live `containers.get`
  (`invalid_grant` → the card says "צריך לחבר מחדש", never "מחובר ✓"). Health lives in
  `app_settings` `gtm_token:<id>` (NOT client_activity — the client's feed shows unknown action
  types raw); client_deletion clears it. `configure_lead_conversion` refuses to publish on a
  mismatch or a dead grant. Control Room shows the same view + last OK time.
  `configure_lead_conversion` is IDEMPOTENT: workspace (by `WORKSPACE_NAME`), trigger and tag are
  looked up by NAME (`gtm_service.ensure_entity`) and reused or updated (PUT with fingerprint) —
  never created twice (a workspace is based on the LIVE version, so a published trigger is
  already there: the client-27 "duplicate name" 400). Failures that are ours retry once, then
  one admin alert; the client sees only the fixed line.
- GTM safety (docs/GTM-SAFETY.md, 2026-11-11): `website_agent.plan_lead_conversion` is the DRY
  RUN (same guards via `_gtm_preflight`, reads only) — the `configure_conversion` card carries
  that plan (container name + GTM-XXXX + account, workspace, every "uallak — …" entity
  create/update/reuse, skipped types + the live tags that caused it, rollback point) in 5
  languages, and the click publishes only if the recomputed plan's signature still matches
  (`gtm_plan_changed`). The card is the client's ONLY publish path; the X-Admin-Key and Control
  Room routes (both take `dry_run`) log `gtm_publish_without_card` first. NOTHING not named
  `gtm_plan.OUR_PREFIX` ("uallak — ") is ever written, deleted or published: `ensure_entity`
  refuses it, `publish_workspace` reads `workspaces.getStatus` and refuses any foreign change
  (`gtm_foreign_entity` + admin alert). Each publish row (`website_conversion_configured`) saves
  the previous live version = the rollback point; `revert_conversion` (card "undo my
  tracking") republishes it when our version is still live, else deletes only "uallak — …"
  entities in workspace "uallak tracking removal" (refused if another entity depends on ours).
  Admin read-only: `/api/admin/gtm/overview`, `/api/admin/gtm/history/{id}`, shown on
  /admin/connections/. No migration (client_activity rows only).
  Store sales next to someone else's purchase tags (§6): never skipped by them; with an
  unpaused foreign GA4 `purchase` tag live the plan is `record_only` (variables + trigger +
  "uallak — purchase record" only, NO second GA4 purchase); their tags are listed in the
  preview as kept; placeholder/date-like G- ids are flagged "needs review" (`tags_needing_review`).
- `core/video_limits.py` — THE Drive → YouTube upload size limit (`VIDEO_UPLOAD_MAX_MB`, 512)
  and chunk size, read by client_state, agent_actions, verification_demo and
  `youtube_content_agent.publish` (the root guard). Uploads STREAM: `drive_service.read_range`
  reads one 8 MiB range at a time into `youtube_service.upload_video_stream`'s resumable session
  (Content-Range per chunk, resume from the server's offset on 308/5xx/dropped connection,
  bounded retries) — memory never grows with the file, and there is no privacy parameter
  (always Private). What bounds the size now is the ~300 s request timeout of a chat click;
  raising it further means moving the upload to a durable job first (as TikTok did:
  `core/tiktok_uploads`). The TikTok side has no cap — see the tiktok_service entry.
- `core/google_ads_health.py` — the same token-health model for Google Ads: the token refresh
  raises `google_ads_service.GrantRevoked` on a 400 `invalid_grant`/`unauthorized_client` (code
  read from the body, never the token); the readers record it per client + grant
  (`app_settings` `gads_token:<id>`, grant = token fingerprint), stop calling Google for it
  (one re-probe per 6 h), answer `needs_reconnect` (Performance card needs_attention/reconnect,
  client_state fact, connect_google_ads card), and ONE plain admin alert per dead grant. A new
  grant (OAuth callback → `forget_grant`) clears it. Deletion and the deletion guard cover the row.
- `core/php_exposure.py` + `core/php_advisory.py` — **PHP2Shell incident** (CVE-2026-109618/
  109619, see `docs/INCIDENT-PHP2SHELL.md`). Our runtime has no PHP; the WordPress sites we build
  (InstaWP) and connect to do. `php_advisory` is the ONE place the fixed versions live.
  `inventory()` = client_accounts `wordpress` rows + `website_provisioned` + assessed/migration
  sites (never a secret, only `has_app_password`). The check is ONE ordinary anonymous HEAD (GET
  fallback) of the homepage reading `X-Powered-By`/`Server` — **never a probe or payload**; the
  `_fetch` seam refuses other methods. `patched` means the site REPORTS a fixed release (a claim,
  not proof — `verified_safe` is always false); vendor builds of old releases and hidden
  versions are `unknown`. Record in `app_settings` `php_exposure:<id>` (deletion clears it, the
  guard covers it); one admin alert per site per status change. Control Room panel (list +
  client), `client_state.site_security` for agents (ACCOUNT_STATE_RULE: never call a site safe),
  admin action `rotate_wordpress_password` (`website_agent.rotate_stored_password`: mint →
  verify → store → revoke old). InstaWP has no documented PHP-version API — manual runbook.
- `core/site_updates.py` — plugin/theme updates via the website agent's cards (2026-11-02,
  `docs/SITE-UPDATES.md`, never run live). Status (REST + wordpress.org directory, PHP/WP
  incompatibility flags) for every connected site → client_state `site_updates` + admin
  `GET /api/admin/site-updates/{id}`. Updates ONLY on sites we host on InstaWP: card
  `update_site_items`, one item at a time, VERIFIED InstaWP site version (files+DB) before each,
  `wp plugin|theme update <slug>` over run-cmd, health check (home + key pages 200, no fatal,
  checkout with WooCommerce, WordPress boots), automatic restore + admin alert on failure.
  No verified backup → nothing runs; the rest goes to the code-only card
  `update_site_items_without_backup` (explicit client click). Never WordPress core. Each item logged
  (`site_update`: who, from→to, backup_ref, result). `tests/test_site_updates.py`.
- `core/operator_agent.py` — **the owner's operator, shown to him as איציק** (`DISPLAY_NAME`;
  floating chat on every admin page via `dashboard/assets/itzik-chat.js` — admin pages only,
  draws nothing without the admin session; badge + one proactive rollback line from
  `core/operator_presence.py`; workspace `/admin/operator/`; model ROUTED per message by rules
  (2026-11-10, `operator_agent.classify`: simple/status → haiku with no / 3 tools, read → sonnet
  without the change tools, write = code/deploy/any change/doubt →
  `model_routing.locked_model("operator")`; tools are always a SUBSET); per-task cost cap
  `operator_task_budget_usd` (admin setting) → ONE "continue?" card; Stop button / "עצור" halts
  BETWEEN steps; `meta.metrics` per reply → the "מדידה" card (docs/OPERATOR.md §Routing, budget,
  stop; `tests/test_operator_budget.py`); `tests/test_itzik.py`. Admin session only,
  never on a client surface). Tier 1 reads (`core/cloud_ops` revisions/logs via the runtime SA,
  alerts, client_state, Control Room, `core/operator_github` history/CI, the deployed code) →
  Hebrew diagnosis + report; Tier 2 (`core/operator_actions`, audited to `alerts` source
  `operator` BEFORE running, fail closed): health check / token refresh / cache clear by the
  agent, rollback / restore / flags (`core/operator_flags`: app_settings override; round-2
  Google flags OFF only) / WhatsApp re-send only on the owner's tap; Tier 3
  (`core/operator_changes`): proposal → PR on `operator/<id>` → merge+deploy
  (`.github/workflows/deploy.yml`, dispatch only, WIF), EACH step behind an emailed one-time
  code (`core/operator_gate`, checked inside operator_changes). Never master, never secrets,
  never `.github/`. **Insight (2026-11-15, `core/operator_insight`):** wide Tier 1 reads
  (integration_health, alert_triage, cost_report, speed_report, scheduler_jobs, error_summary),
  his notebook (`task_note` → app_settings `operator_memory:current`, back as a block after the
  cached prompt; `suggest_improvement` → an idea card, nothing runs), a code-built "what can you
  do" answer, a progress line with a MEASURED time estimate (`/api/admin/operator/progress`), and
  two Tier 2 actions (`check_client_connections` by the agent, reads only; `resolve_alert_group`
  owner tap only) — tiers and approvals unchanged, `tests/test_operator_insight.py`.
  **Alert hygiene (`core/alert_hygiene`):** ONE open alert per key at the one sink
  (`master_agent._persist_alert`); connection alerts close themselves on the dead→ok transition
  (`connection_works`); `upsert_account` updates the NEWEST row (the one readers take).
  Setup: `scripts/setup_operator.sh`. See `docs/OPERATOR.md`;
  `tests/test_operator.py`. CI: `.github/workflows/tests.yml` runs `scripts/run_tests.py`.
- `core/model_routing.py` — **the ONE place chat models are named** (`TIER_MODELS` simple/
  standard/heavy = haiku/sonnet/opus 5.5, `ROLE_OVERRIDES`: interview + operator (איציק)
  locked to heavy — for the operator that is the ceiling for code/deploy/changes; its cheaper
  kinds take their tier from `TIER_MODELS` via `operator_agent.model_for`). Client chat turns
  (`CHAT_ROLES` = manager + specialists, since 2026-11-11) are routed by `core/chat_route` RULES
  only (no router call; doubt goes UP) → one-tier-up retry on empty/malformed/low-confidence/error.
  Other roles: rules → haiku router (4 s timeout → standard). Flag `MODEL_ROUTING_ENABLED` (operator_flags, default
  ON; off = all opus). Per-turn log `chat_turn_routes` (migrations/2026-11-01-chat-routing.sql),
  admin page `/admin/models/`. Prompt caching: `claude_json.cached_system()` — static prompt
  cached, client data after it. `tests/test_model_routing.py`, `tests/test_prompt_caching.py`.
- `core/chat_rollover.py` — every chat window (client × agent channel) opens fresh at 08:00
  Asia/Jerusalem: haiku summary → `chat_summaries` (migrations/2026-11-01-chat-rollover.sql),
  messages stay in client_communications (never deleted), agent context = latest summary + ≤2
  earlier (`window()`, payload `previous_days`). Deferred while the client wrote in the last 30
  min; failed summary (after one retry) = old window kept + admin alert. Job
  `GET /api/chat/rollover` (scripts/schedule_jobs.sh — the ONE scheduler entry point: its
  `# BEGIN JOBS` table is the single source of truth for every job we own, each job's method must
  be the one the route registers (tested); create uses `--headers`, update `--update-headers`; key
  from Secret Manager, never printed; `--audit` lists EVERY job in the project with last attempt,
  managed-or-not and method-vs-route flags, via `scripts/scheduler_audit.py`, never reading
  headers), flag `CHAT_ROLLOVER_ENABLED`
  (default ON). Dashboard line "יום חדש, הכול שמור". `tests/test_chat_rollover.py`.
- `agents/morning_briefing.py` — the client's ONE daily message (2026-11-02): `GET
  /api/engagement/morning`, job `engagement-morning` 08:30 Sun-Fri (after the rollover), in the
  chosen manager's voice in the dashboard chat; ≤3 lines (Friday/erev 2), one code-built approval
  link (`/dashboard/?approve=card:<id>&persona=<p>`, opened by the dashboard), nothing on
  Shabbat/chag/Yom HaZikaron (`israel_calendar.day_info`), one LLM call per client per day (no
  retry; code text on failure), urgent items pushed once per issue (WhatsApp, else email). The
  daily sales email (`run_daily_engagement`, job `engagement-daily`) is RETIRED and folded in;
  the login moment only says what is new since the briefing; a deferred rollover cuts AT the
  briefing (`chat_rollover.briefing_boundary`). `tests/test_morning_briefing.py`.
- `core/admin_view.py` — admin "כניסה כלקוח": the client's own dashboard, READ-ONLY, from
  the admin client list. Its own signed `admin_view` cookie bound to the admin session (2 h),
  resolved first inside `_require_session` and allowed only for endpoints in
  `READ_ENDPOINTS` (an allowlist — a new client endpoint is blocked there until added).
  Never a client session; the client's password/login codes/session_version are never
  touched. A card can be decided only with `staff_action` AND only if
  `agent_actions.staff_may_decide` (Control-Room-approvable) → `decided_by='staff'`. Start,
  stop and each staff decision are audited to `alerts` source `admin_view` (protected in
  `bulk_delete.AUDIT_SOURCES`); no audit row → no view / no decision. Access modes per
  platform (client invites vs uallak opens): `docs/ACCESS-MODES.md`.
- `core/deletion_guard.py` — while a client is being deleted (and after), every Supabase
  POST/PATCH carrying that client_id is refused at the one HTTP choke point (a pre-send hook
  in `core/db_retry.py`); sessions/logins, the PayPal webhook and lead capture check it too.
- `core/bulk_delete.py` — admin bulk delete for clients (via `delete_clients`, one chunk
  per request, the chunk's clients together), sales leads (a lead linked to a client is protected), a client's own leads, and
  alerts (deletion audit entries are protected). Typed phrase "מחק N", cap
  `BULK_DELETE_MAX` (50), per-item deleted/failed/skipped, one `bulk_delete` audit alert per
  batch. The admin UI only ever batches rows that are currently rendered.
- `core/redaction.py` — the ONE "looks like a key/password" definition; `redact()` runs on
  every stored chat message (client chat, sales transcript + answers, admin agent chat) and
  inside `log_step`/`agent_alert`/`master_agent.alert`.
- Client ↔ sales lead is matched by **client_id only** (`lead_tracking.client_sales_lead`) —
  the email fallback is gone; a missing link alerts admin once, never guesses.
- Costs (`cost_tracker.record_cost`) always have an owner: client_id, `INTERNAL`, or the
  sales-chat lead via `cost_owner()` (moved to the client on conversion), plus a metering
  `cost_category` (chat/proposal/content/media/seo/infra). Admin view: Control Room list.
- `core/chat_guard.py` — runs before a client chat message is stored or sent to a model:
  key/password-looking messages are never stored, plus the per-client length and daily caps
  (`client_settings`: `chat_max_message_chars`, `chat_daily_message_cap`). Client chat turns
  run on `claude_json.CHAT_TURN_MODEL` (the strong model); deliverables stay on `DEFAULT_MODEL`.
- `core/connection_help.py` — one config entry per connection; the dashboard's "עזרה"
  buttons render from ACTIVE entries, and the concierge may only give that entry's links
  (`strip_foreign_links`). Every URL there already existed in the code — never add a guessed
  one; leave `url` empty instead.
- **Approval cards in the chat (2026-11-17, `docs/CHAT-APPROVALS.md`)**: `core/chat_approval` — a typed yes runs
  the card EXACTLY like the button (same `decide()`): the chat model sets `card_decision` {verdict approve|cancel|stop|undo,
  card_id} from `pending_cards`/`running_cards` in its payload; `FAST_APPROVE`/`FAST_STOP` are only a fast path (one card).
  Several cards → one question. Slow runs wait `STOP_WINDOW_SECONDS` (`_execute_after_window`); `stop_run` cancels inside it.
  **Stop at ANY stage (2026-11-19):** every running card has a Stop button (`decision: "stop"`) and a typed stop works the
  whole time — `agent_actions.stop_action` by the action's ONE stop mode (`STOP_DISCARD` / `STOP_JOB` / `STOP_FINISH`; a new
  slow action must be added to one, `tests/test_stop_anywhere.py`); a stopped run can't post or propose (`_run_stopped`).
  **A run in its own request (2026-11-25):** request-based CPU = a thread after the response only moves while a request is
  in flight. `DRIVE_IN_REQUEST` actions (post production) run their WHOLE pass inside `POST /api/actions/{id}/drive`
  (the service calls itself, `run_in_own_request`); the minute tick only re-sends a lost call (`drive_due`). Bound ~290 s.
  A post's generations and poses run in parallel (cap 4), budget reserved per running job (docs/POST-BRIEF.md §10).
  `UNDO` map → one undo card when done. `claim_guard` (no "card below" without a card) + `loop_guard` (3rd repeat → the
  exact blocker) run in `_client_chat_answer`. The dashboard re-appends a known card at the BOTTOM (never `return` on a
  duplicate) and draws the bar from `progress.fraction` / `expected_seconds` (task_eta, >=5 runs) / none.
- **Chat automation (2026-11-17, `docs/CHAT-AUTOMATION.md`)**: `core/chat_automation` — the home card's "ספרו לי עוד"
  opens the manager's sales talk (`SALES_RULE` = `support_agent._AUTOMATION_RULE`: value, industry example, ready guesses,
  bridge + a team member, one-off setup + software subscription, NO number) that ends in ONE card `book_automation_call`
  (a tracked team request, topic `automation_call` in `CARD_TEAM_TOPICS` — never a model handoff). No vendor name, no
  account question, no connect step anywhere in it (`tests/test_chat_automation.py`). The admin side below is unchanged.
- `core/automation_service.py` — ManyChat (Make was retired 2026-10-31: those automations are built
  in-house; `RETIRED_VENDORS` — never offered, but a client's stored row is left intact and
  ownership/disconnect still see it), the one integration that is deliberately
  NOT a self-service connect flow: no fixed price, no OAuth, no client-facing credential
  form. The client dashboard shows informational cards that route to WhatsApp or the general
  concierge; Johnny scopes and prices it by hand and stores the client's login in the admin
  drawer (a `client_accounts` row per vendor, same shape as the WordPress Application
  Password). `support_agent._AUTOMATION_RULE` must keep forbidding `upgrade_request` for
  these — the pricing brain would invent a number. See `HANDOFF-marketing-automation.md`.
- `agents/qa_agent.py` (numeric, no LLM) → `agents/qa_agent_content.py` (merged content +
  master review) run after `build_proposal`.
- `core/lead_tracking.py` — the sales chat's lead lifecycle and traffic-source
  attribution. A `leads` row is opened when someone LANDS on the chat (not when
  a proposal is built), which is what makes source, first-contact time and
  drop-off knowable. Also owns the outbound tagging scheme
  (`GOOGLE_ADS_FINAL_URL_SUFFIX` / `META_URL_TAGS`) that google_ads_agent and
  meta_ads_agent stamp on campaigns they create — read side and write side of
  attribution deliberately live in one file. `dropped_off` is DERIVED at read
  time from `last_activity_at`, never stored. See `HANDOFF-crm-leads.md`.
- `core/lead_volume.py` — per-client lead-volume PRICING TIERS (value-based, gates
  nothing) plus uallak's own Supabase footprint watch. The two are deliberately
  never joined. **`count_client_leads()` is a documented placeholder seam**: no
  table stores leads delivered *to* a client (`leads` is uallak's OWN funnel —
  one row per client, the conversation that sold them), so it approximates with
  Google/Meta ad conversions and always reports `complete: False`. Tier crossings
  alert admin only — nothing bills automatically. See `HANDOFF-lead-volume-tiers.md`.
- `core/control_room.py` — the admin "חדר בקרה" (own nav tab): triage list → per-client
  view (activity, organic-vs-paid, client-matched alerts, feedback, "needs your
  attention") + Johnny's private chat with that client's personas. Alerts have no
  client_id — matched on the "client {id}" text convention, so keep writing it. The chat
  lives in `admin_agent_chat` (migration `2026-10-13-admin-agent-chat.sql`) and must
  NEVER move to `client_communications`/`client_activity`: both reach the client (chat
  history + data export). Answers are grounded in a per-question data block with explicit
  `data_gaps`; read-only like the client personas. See `HANDOFF-control-room.md`.
- `core/client_state.py` — **the** read-only account snapshot every agent answers from
  (client concierge, every persona, the Control Room): connections + health, website tracking
  (container, site match, missing scopes, lead event live), campaigns, spend vs stated budget,
  leads/CRM, approvals, site, landing pages, media, site security (PHP2Shell, stored check only). Built ONLY from existing readers
  (`performance.channel_statuses`, `gtm_connection.connection_view`, …), cached per section
  (`SECTION_TTL`), failures never cached and never shown to a model — they become data topics
  (`failed_topics`) for the fixed line, or Control Room `data_gaps`. Agents must never answer
  "I can't see it / go check / I'll pass it on" for anything in it (`ACCOUNT_STATE_RULE`).
- `core/agent_actions.py` — the ONLY way an agent sets something in motion: model returns
  `proposed_action` → `propose()` validates against the `ACTIONS` whitelist (who may propose,
  `internal_only`, availability from client_state, every param) and stores a proposal + card →
  only a human click (`decide()`) runs it, re-checked from the STORED row, claimed by
  compare-and-set (double click = one run). Runners are the SAME functions the fallback
  buttons call (`core/verification_demo` for the Google demo, `configure_lead_conversion`,
  `decide_suggestion`, OAuth start routes). `approver` client = one click; admin = staff
  request in the Control Room; `admin_proposable` = a client action the Control Room chat may
  also propose (staff approve it there). Google verification v3 (2026-10-30): every sensitive
  Google scope has a client-approved chat card — `google_ads_test_campaign` (PAUSED, internal
  test clients), `publish_youtube_from_media` (Private), `configure_conversion` (lead tag in
  the client's own GTM, client-approved; each failure `reason` → its own plain-language
  refusal). docs/GOOGLE-SCOPES.md holds the evidence matrix and the video v3 script;
  `tests/test_google_scope_flows.py` guards both.
  **ONE Google consent (2026-11-10, docs/GOOGLE-SCOPES.md §One consent):**
  - Google Ads, YouTube and Tag Manager connects ALL ask for exactly the six Cloud Console
    scopes on one screen, via `core/google_scopes.consent_url`.
  - `GOOGLE_SCOPES` is the single source of truth and the only file where those strings are
    written. The per-product lists are slices of it.
  - The request is offline with prompt=consent. It never sends include_granted_scopes,
    select_account or login_hint.
  - Each product keeps its own callback and row. Tokens are never copied across products.
  - Old 3-scope grants are refused by `gtm_missing_scopes` before any write. The client then
    gets the one calm `connect_tag_manager` card ("one more permission").
  - Admin, on `/admin/connections/`:
    - read-only `GET /api/admin/google/scopes?client_id=27` (tokeninfo, never a token);
    - `GET /api/admin/google/reconnect/{id}?product=gtm|youtube`, internal clients only.
  - Tests: `tests/test_google_one_consent.py`, plus `GtmScopeEnforced` in
    `tests/test_google_scope_flows.py`.

  **Google round 2 (built 2026-10-30, OFF)**:
  Gmail send (`core/gmail_service.py` send-only + `core/gmail_outreach.py`, card
  `send_outreach_email`, client-approved per email, address must be on the business's own
  site, opt-out line, 10/day per client from `outreach_sends`, suppression first) and Search
  Console read (`core/search_console_service.py`), behind `GMAIL_SEND_ENABLED` /
  `SEARCH_CONSOLE_ENABLED` (`core/round2_flags.py`). Off = never requested, routes 404, cards
  hidden. Needs `migrations/2026-10-30-gmail-outreach.sql` before switching on.
  **THE ROUND SUBMITTED IS TWO SCOPES ONLY (owner, 2026-12-06): Search Console + Analytics. Gmail send and `drive.file` stay OFF for a later round - the privacy policy says we do not access them; sections 3, 4, 8, 9 of `/privacy/` (+ `/he/`) describe the two and must stay in step with the code (`tests/test_privacy_round2.py`).** **Round 2 also (built 2026-10-31, OFF):** Analytics read
  (`analytics.readonly`, `ANALYTICS_ENABLED`): `core/analytics_service.py` (accountSummaries +
  runReport only) → `core/site_traffic.py` (THE reader: 1 h cache, today / yesterday / 7·30·90
  days + previous, sources; "no data yet" ≠ 0 — a period before the property's first session is
  None; `compare()` is the only trend maker, and a trend exists only when BOTH periods are fully
  recorded) → performance channel `website_traffic` + `traffic` block, client_state
  `website_traffic`, the greeting's `site_traffic` fact. Client-owned Drive (`drive.file`,
  `DRIVE_FILE_ENABLED`): **`core/drive_storage.py` is the ONE storage seam** — `location()`
  (client's Drive only when flag on + active `google_drive_file` row + pointer flipped; any
  doubt = our Shared Drive) and `scope()` / `@scoped` (whose credentials a Drive call uses, via
  `drive_service._auth_override`). Every Drive reader/writer is `@drive_storage.scoped`; only
  drive_storage reads `DRIVE_MEDIA_FOLDER_ID`. A new Drive caller must be scoped too
  (`tests/test_round2_analytics_drive.py`). Migration (`core/drive_migration.py`, admin): copy →
  verify (size + md5) → flip → free (typed phrase + re-verify) — never a delete before a
  verification. Shared Drive size alert: `POST /api/admin/drive/usage-scan` (admin cookie, the
  button) and its cron twin `GET /api/drive/usage-scan` (X-Admin-Key, daily scheduler job
  `drive-usage-scan` in `scripts/schedule_jobs.sh`). `DRIVE_SHARED_ALERT_GB` alerts ONCE per client
  per status change (over / back under), stored in app_settings `drive_usage:<id>`.
  **Outreach page** (`core/outreach_tracker`, client view "פניות לעסקים" + admin tab + export):
  one row per business, status DERIVED at read time from prospect_contacts / agent_actions /
  outreach_sends / outreach_marks / suppression. We never read mail, so "ענו" / "ביקשו להסיר" /
  "חזר" are the client's clicks; "ביקשו להסיר" writes the suppression list FIRST. One
  client-approved follow-up per business ever (`send_outreach_followup`,
  `outreach_policy.followup_refusal`, lawyer question before switching on). With the flag
  off, a draft card still appears but its Approve is blocked without claiming it
  (`approve_blocked`). Export (CSV ± BOM, xlsx, docx, print-PDF) is built for the SESSION's
  client only, Hebrew columns only, no Google API. Tests: `tests/test_outreach_tracker.py`. Round-1 scope
  lists must not change — `tests/test_google_round2.py`; doc `docs/GOOGLE-ROUND2.md`. Table `agent_actions` (migrations/2026-10-21-agent-actions.sql)
  holds no Google data. Adding an action = one dict in `ACTIONS` + a test in
  `tests/test_agent_actions.py` (stdlib unittest, runnable without deps).
  `publish_youtube_from_media` is the first client-approved action that WRITES to Google: a
  video from the client's own Drive media folder (`drive_file_id` re-proven by drive_mirror's
  parents walk at proposal AND at approval; video MIME, within `core/video_limits`) →
  `youtube_content_agent.publish`,
  always Private (no privacy param exists on the path), max
  `youtube_content_agent.DAILY_UPLOADS_PER_CLIENT` (3) per client per UTC day — refused with its
  own plain line (`refusals`), no alert. The card names the file from Drive's metadata, never the
  model's words; the done line carries the YouTube Studio link.
- `agents/youtube_metadata.py` — the title, description (1-3 links to the client's OWN pages,
  tagged with `lead_tracking.tag_youtube_link`), 3-5 hashtags, tags, category and language that
  `publish_youtube_from_media`'s card shows and the click uploads. One entry point
  (`prepare_publish`, the action's `prepare` hook), seo_article's shape: ground (request, file
  name, client_knowledge + organic_target_phrases, CACHED research, live page inventory, at most
  one cached `search_videos`) → draft or ONE clarifying question → critique → one revise; code
  then enforces every limit and rule, and `revalidate_stored` re-checks the STORED proposal at
  the click. Client changes in chat re-propose (`change_request`, max 3 per proposal). The
  metadata is written from context ONLY — no frames, audio, transcript or video analysis.
  **"Watching the video" is a deliberate future premium-tier feature, not built — do not add
  frame extraction, ffmpeg, transcription or video analysis to this path by accident.**
- `agents/seo_article.py` — HOW articles are written (seo_agent.write_article keeps the
  policy gates and stays the one entry point): live site grounding (real pages/posts,
  tone samples, primary language, translation plugin), client_knowledge + CACHED research
  only, one web-search intent call, brief → draft → critique → revise. Code enforces links
  (site pages + the client's requested link only) and collects `[placeholder: ...]` for
  facts the data lacks — never invented. From chat it runs as a BackgroundTasks job; the
  outcome is posted into אורי's thread and the window polls for it (append-only).
- `core/client_settings.py` — per-client limits (weekly article cap, package check,
  repeat-topic block, scheduled "auto articles", draft revision cap), defaults by TIER
  (paying keeps every brake; billing_exempt gets none and no scheduled writing - EXCEPT the package check, on for
  both since 2026-12-05: a billing exemption is never a gate exemption). One
  `app_settings` row per client (`client_settings:<id>`), no migration; edited in the
  Control Room. `admin_service.get_settings` skips those keys.
- `core/chat_fallback.py` — **no client-facing chat ever dead-ends on an error.** Two
  distinct cases: OUT OF SCOPE (model works; it answers in its own voice, flags
  `out_of_scope`, we alert) and TECHNICAL (something broke; FIXED per-persona,
  per-language reply, no codes/"system error", we alert). `support_agent`'s
  `answer_support_question` / `answer_persona_question` never raise and never return an
  empty reply — catch `Exception`, not `ClaudeJSONError` (API timeouts aren't JSON errors).
  Every chat alert goes through `alert_handoff()` (deduped via a `client_activity`
  `issue_key` row, ISSUE_DEDUP_DAYS-style; prospects dedupe in memory). Don't add a raw
  `agent_alert` or a generic "תקלה" line to a chat path. See `HANDOFF-graceful-chat.md`.
  **Manager, not switchboard (2026-10-31):** a handoff is only for a licensed-professional or
  commercial decision (or hand work the client wants now), never for what an action does, and no
  chat sends the client to another chat. A handoff is REAL: `agent_actions.open_team_request`
  stores a `team_request` row (code-only, approver admin, 14-day life) → a Control Room
  "needs attention" item ("טופל" / "לסגור"), a status card in the client's chat, one fixed
  sentence (`TEAM_REQUEST_OPENED`), and `client_state.team_requests`. Capabilities outside the
  package are `client_state.package.not_in_package` / `connection_status.not_in_plan` (one rule:
  `client_journey.step_in_services`) — explained with an upgrade offer, and marked on the
  dashboard cards. Guarded by `tests/test_concierge_manager.py`.
  **Chat parity + no "team" fallback (2026-11-02, `docs/CHAT_PARITY.md`):**
  - Everything the client dashboard does, the manager chat can do. `core/chat_parity.PARITY`
    maps every session-gated client route to a chat action, an `account_state` read, a chat
    field, an explicit not-in-chat reason, or a P1–P3 gap.
  - `tests/test_chat_parity.py` fails on a new route or dashboard `/api/` call with no entry.
    A new button ships with its chat path or its reason.
  - Team requests are ONLY `legal` / `tax` / `contract` / `billing` / `package_exception`
    (`agent_actions.TEAM_REQUEST_TOPICS`; refund → billing). Retired topics on older rows
    still close.
  - Anything else the chat can't do: the reply says so honestly and offers the closest thing,
    and the model sets `capability_gap`. Code (`support_agent._follow_up`) raises
    `chat_fallback.alert_capability_gap`: an admin alert with source `capability_gap`, deduped
    7 days, never shown to the client as a request.
  - A refused card is `NO_CARD` (an honest "nothing was opened") plus that alert.
  - NOTHING THAT ISN'T THERE: never mention a page, draft, campaign, file or request that
    `account_state` doesn't show. This is the prompt rule in `ACCOUNT_STATE_RULE`, backed by
    `support_agent._guard_invented` for landing pages.
  - Guarded by `tests/test_landing_chat.py`.
  **Online store, READ-ONLY + per-client conversion types (2026-11-02, `docs/STORE.md`):**
  - `core/woocommerce_service.py` has GET only (a test scans for writes); `agents/store_agent.py`
    reads orders / sales / refunds for אורי (`payload["store"]`, live per message) and
    `client_state.store` (30-day aggregates). Customer names, addresses, phones and e-mails:
    only on an explicit ask for one order, answered by code before any model, masked in the
    stored chat. Never in the DB, logs, alerts, cost rows or the cache.
  - `clients.conversion_types` (form_submit / whatsapp_click / phone_click / store_sales,
    default form_submit) is the client's own choice via the `set_conversion_types` card —
    never a new hardcoded default. `configure_lead_conversion` builds one trigger + tag per
    selected Tag Manager type, by name, skipping what is live. Guarded by
    `tests/test_store_reads.py`, `tests/test_conversion_types.py`, `tests/test_google_scope_flows.py`.
  - **Sales + purchases (2026-11-07):** ONE sale definition, `woocommerce_service.SALE_STATUSES`
    (processing + completed; on-hold/pending and cancelled/failed/refunded only ever beside it), read
    by Performance, client_state, אורי and the manager (live store read in both chats). store_sales
    in Tag Manager = ONE GA4 `purchase` on the order-received page (`gtm_service.PURCHASE`: once per
    order via browser memory, total/currency when exposed, verified on the live version, nothing
    installed on the site). A store_sales-only client (27) gets NO lead trigger from any path — an
    unreadable choice sets up nothing (`conversion_types.gtm_types_for`). Purchases by source can't
    be read back without round-2 Analytics — never claimed. `tests/test_store_purchase.py`.
  **A failed data read never reaches the model** (no error blocks, no "unavailable"
  list, no chat_fallback rows in `recent_activity`). The model labels each message's
  `data_topic`, and code shows the fixed "can't pull that up" line only when that topic's
  read failed in the same turn. Don't reintroduce failure state as prompt context. See
  `HANDOFF-chat-data-availability.md`.
- `core/client_auth.py` — client credentials. Auth is **custom, not Supabase Auth**:
  `/api/checkout` creates the `clients` row (before PayPal), and every login ends in the
  HMAC `session` cookie from `core/session.py`. Three ways in: emailed 6-digit code
  (the original, always available), password (stdlib scrypt), Google sign-in
  (openid + userinfo.email only; signs in an EXISTING client by verified email, never
  creates one). **The FIRST Google sign-in to an account links nothing until the emailed
  login code is entered** (`google_callback_outcome` → `start_google_link` → POST
  `/api/oauth/google-login/verify-code` → `complete_google_link`): the pending step is a
  10-minute HttpOnly cookie (`session.create_google_link_token`, bound to the sign-in nonce
  cookie and to the exact `login_codes` row, which is what makes it single-use); same code
  expiry and attempt limit as code login. A linked `sub` signs in directly; a different `sub`
  is refused. Activity rows `google_link_code_sent` / `google_link_verified` (no code, ever)
  are hidden from the client feed. **A password is only ever set via a fresh emailed code**
  (`set_password_with_code`): post-payment setup, forgot-password and admin reset are
  that one path. Password change/reset bumps `clients.session_version`, which kills
  every other cookie. Admin "New Client" creates a **`billing_exempt`** account (no
  PayPal, excluded from MRR/counts/margins) whose services GRANT is an
  `account_created_by_admin` activity row that `client_journey._chosen_package` reads
  in place of a checkout package. Credential columns are stripped by
  `client_agent.public_client()` wherever a full row leaves the server. Needs
  `migrations/2026-10-13-client-auth.sql`. See `HANDOFF-client-signup.md`.
- `core/paypal_service.py` — **Sandbox base URL hardcoded**; not live.
- `core/drive_service.py` — Google Drive archive for offboarded clients (service account
  via `GOOGLE_SERVICE_ACCOUNT_JSON`, folder `DRIVE_ARCHIVE_FOLDER_ID`). Closure/transfer
  exports the full client record to Drive, then purges the live rows to a PII-stripped
  tombstone; offboarded clients are hard-locked out of login. Client MEDIA files go wherever
  `core/drive_storage.location` says (our Shared Drive today; the client's own Drive behind
  `DRIVE_FILE_ENABLED`) — never pick a destination in a caller.
- `core/drive_mirror.py` + `core/drive_download.py` — the Media tab's live listing of
  the client's Drive folder, and its preview/direct-download proxy. A file id from the
  browser is authorised ONLY by walking Drive `parents` up to the client's root, fresh
  per request. **Videos are never DOWNLOADED through our server (any role); images/documents
  only up to `media_download_max_mb` (default 20)** — enforced in `drive_download.plan()`
  (OpenInDrive → 200 `open_in_drive` / 303 to Drive), not just the UI. The one exception is
  the built-in PLAYER (`plan_play`, `/api/client/media-drive/play/<id>`): videos up to
  `media_video_play_max_mb` (admin setting, default 100), 206 Range pieces of ≤ 4 MiB streamed,
  memory flat. **Inline only for raster images**: this origin carries the session cookie, so
  everything else is an attachment. Shared UI: `dashboard/assets/media-viewer.js`.
  See `HANDOFF-media-download.md`.
- **Media tab + file lookup (2026-11-11, `docs/MEDIA-TAB.md`)**: `core/media_search` is THE
  file-name matcher (every script, case/space/_/- ignored, extension ignored for an exact
  match) — the tab's search box (`core/media_library.view` over `drive_mirror.catalog`, the
  whole tree, 120 s cache) and the agents' `find_media_file` (`drive_mirror.find`) both use it;
  never add a second one. `find_media_file`'s `for` is optional: no purpose = a LOOKUP answered
  as a plain line, never a stored card (this was client 27's `invalid_params`). Tab: search /
  type / folder / sort, silent Drive check on open, "New" badges (app_settings
  `media_seen:<id>`, deletion + guard cover it), "Sent" badges, duplicates show folder + date,
  multi-select → ONE `send_tiktok_batch` card (2–10 videos, a durable job each) or one YouTube
  card. `tests/test_media_tab.py`.
- **Add by link / attach from anywhere / merge folders (2026-11-11, `docs/DRIVE-PULL.md`)**:
  - **Add by link** (`drive_pull.add_by_link`), on the same durable job as the pull page.
    - Where: the Media tab field (`/api/client/media/add-link`, `for_client`: never from our own
      Shared Drive), `/admin/drive/`, and the chat card `add_media_from_drive_link`.
    - The card: a pasted Drive link → code proposes it (`support_agent._drive_link_turn`).
  - **Attach from anywhere** (`find_anywhere`, `corpora=allDrives`): admin only. Card
    `attach_existing_media`, with approver admin, never offered to a client.
  - **Merge** (`core/drive_merge`): copies the second folder into the connected one with the same
    sub-folders and skips same name+size. It deletes nothing.
  - **One resolver.** The writer calls `shared_client_root(strict=True)`: a Drive error never
    creates a second folder.
  - **Real-data check:** `scripts/diagnose_media.py 27 "test 3"`. `tests/test_drive_link.py`.
    It calls the agents' own `agent_actions.find_media_lookup` and `media_library.view`, and names
    files missing from the catalog (`catalog_missing`).
  - **Catalog = one `list_children` per folder (2026-11-12).** NEVER a multi-parent
    `('a' in parents or …)` query: on the Shared Drive it hid hand-dropped files. That was client 27's
    "test3.mp4 not found" (docs/DRIVE-PULL.md §Why test3.mp4). `tests/test_media_find_real_names.py`.
  - **A link to a file already in the client's folder** is answered "already there (folder)"
    (`drive_pull.AlreadyInFolder`), copies nothing, and drops the cached listings. It is never
    refused as `own_storage`.
- **Connected Drive folders (2026-11-23, `docs/DRIVE-FOLDERS.md`)**: the client shares existing folders
  with the service account and pastes the link (NO OAuth scope — the OAuth app is in review). `core/drive_folders`:
  role inferred from the name (else ONE vision call on ≤8 samples), saved ONLY after the client confirms; subfolders
  inherit / override / exclude; distinct Hebrew errors (not shared / Shared Drive membership / bad link). The role
  ranks/filters assets only — every connected folder is read_write; there is no usage-rights gate (both removed
  2026-11-23 by the manager's decision — do not reintroduce either).
  `core/drive_assets`: tier-0 metadata, descriptive names skip vision, dHash dedupe, 512 px, CLASSIFY_MODEL batches,
  video = ONE first non-black frame (ffmpeg in the Dockerfile — not the youtube_metadata path), newest first.
  Free cap `client_settings.drive_assets_free_items` (150): metered cost, quote, ONE billing request, credits resume
  (`/api/admin/drive-assets/{id}/credits`). Daily job `drive-assets-scan`. `find_assets` is searched FIRST by
  `media_agent.generate_from_brief` (the agent chooses; REFERENCED by its own file_id, never copied — `core/asset_refs`:
  a working copy only where an operation needs one (Meta's public link), deleted when it returns; the publish snapshot was
  removed 2026-11-24 for `core/drive_backup`: what WE produced and the manager approved → "uallak/<posts|slides|images|video>/<YYYY-MM>"
  inside a writable folder the client shared, exactly once, never a client-owned file; none writable = said in the Media tab);
  a proof slide / real-only format with nothing real = objection. A social_output folder is never indexed. The connect flow
  is on the MEDIA tab (2026-11-24; settings links there); the old pull's copy-by-link control is gone from it
  (`/admin/drive/` only, labelled), and pulled copies whose source is still theirs = the "pulled duplicates" chip. NO blind daily walk
  (2026-11-23): `check_changes` asks Drive's changes feed per stored token (nothing changed = nothing listed; a bad
  token = one walk); "I uploaded the photos" in chat (`core/drive_index_chat`) and an agent's first look
  (`ensure_indexed`) index at once; `verify_usable` at use time marks a vanished file `missing` and picks the next.
  Descriptions: `core/asset_describe` (fields, category-aware, controlled tags, `prompt_version` → re-describe
  only outdated). The agents see a SUMMARY
  in `client_state.connected_folders` (folders, role, counts by image/video — never the file list).
  `tests/test_drive_folders.py`, `tests/test_connected_summary.py`.
- **Media library (2026-11-23, `docs/MEDIA-LIBRARY.md`)**: `core/media_inventory` — every media item (generated,
  slides, copies, uploads in our folder + the connected-folder index) with source, folder, size, usage (Social queue +
  content plan), filters, summary. Delete single/bulk in TWO modes: `index` (out of the index — `drive_mirror.catalog`
  filters `media_library:<id>.removed`, drive_assets `state: removed` — the file stays) and `file`
  (`drive_service.delete_file`: delete, else trash; then out of the index — a FAILED delete leaves the index too, with a
  reason code shown in plain Hebrew, detail only in the log), in ANY folder, no role restriction. ONE
  preview (count, size, folders, affected waiting/approved posts — shown, never blocking). Log `media_deletions:<id>`
  in the Control Room. Retention OFF by default (manager: on + N days; runs in `drive-assets-scan`). Do not add guards
  or confirmations to it. The UI lives IN the Media tab (`#mediaLib` + `#libSummary`; no separate screen / nav item —
  `libUI`, `invLoad`, `invRender`). ONE grid since 2026-11-24 (the Drive list is gone; every action on the card,
  hidden where it does not apply — `libCan`; select-all minus `exclude`; Shift ranges; mouse drag selection; folder
  list `folder_list`). `tests/test_media_inventory.py`,
  `tests/test_media_tab_library.py`.
- **Pull from Drive + find by name (2026-11-11, `docs/DRIVE-PULL.md`)**:
  - **Pull page.** `/admin/drive/` (`core/drive_pull`, admin only): the owner shares ONE
    folder with the service account and pastes its link. Files are COPIED INSIDE Drive
    (`drive_service.copy_file`, `supportsAllDrives`) into the client's
    `videos/` / `images/` / `documents/`.
    - It is a durable job: app_settings `drive_pull:<id>` plus the lease
      `drive_pull_lock:<id>`, idempotent via `appProperties.uallak_pulled_from`.
    - It is moved by the page's poll and by `/api/tiktok/uploads/run`.
    - When the job ends, usage is shown against `DRIVE_SHARED_ALERT_GB`.
  - **Same rule for writer and readers.** `media_agent.ensure_client_media_root` now reuses
    `drive_mirror.shared_client_root`; a "no folder" answer is never cached.
  - **Whole tree.** The agents' list is `drive_mirror.newest`, covering every subfolder;
    shortcuts are their own kind.
  - **Find by name.** `drive_mirror.find` backs the card `find_media_file`: one match → the
    real card, several → ONE choice card (`next_card`), none → `media_file_not_found`.
  - **Diagnostic.** `GET /api/admin/drive/diagnose/{id}` shows the raw Drive listing next to
    what the Media tab and the agents show.
  - No new scope, env var or migration. `tests/test_drive_pull.py`.
- `core/client_leads.py` — the leads a CLIENT receives (`client_leads` table), fed by the
  PUBLIC signed-token endpoint `POST /api/leads/capture/{token}` that a form on the client's
  own site posts to. Read the module docstring before touching it: this is NOT
  `core/lead_tracking.py`'s `leads`. On sites WE build, that form is injected into the
  contact page automatically at provision time (`website_agent.install_lead_capture_form`,
  see the website skill) — the client never handles the token or an embed snippet; the
  manual snippet is now only a labelled fallback for sites we don't manage.
  See `HANDOFF-client-dashboard-nav.md` and `HANDOFF-lead-capture-autowire.md`.
- **Existing-site path (`website_agent.assess_existing_site`)** — a client with a site
  gets ONE of two different offers, decided by automatic anonymous detection
  (`wordpress_service.detect_wordpress`): WordPress → **migration**, anything else
  *including unreachable* → **rebuild**. Uncertainty routes to rebuild on purpose.
  **Migration is a human runbook, not an API call**: InstaWP's migration is
  dashboard-driven and needs an interactive WP-admin authorization our backend cannot
  perform. The rebuild path reuses `request_self_provision` (entitlement + duplicate
  guards intact), never a second door into `provision_site`. All expectation-setting is
  FIXED Hebrew text in אורי's chat thread — it's a promise, so it must not drift.
  See `HANDOFF-existing-site.md`.
- **WordPress connect is ONE-CLICK by default** (`website_agent.start_authorize_connect` /
  `complete_authorize_connect`, `/api/website/authorize/{start,callback,rejected}`): WP
  core's `authorize-application.php` approval screen, discovered first via the anonymous
  REST index (`wordpress_service.discover_authorization`). The password arrives in a URL
  query string, so it is **rotated** immediately (mint fresh over REST, delete the
  URL-borne one) before `connect_site()` stores it exactly like a pasted one. The manual
  Application Password form (`/api/website/connect`) stays as the fallback. See
  `HANDOFF-wordpress-oneclick.md`.
- `core/crm_service.py` + `agents/crm_agent.py` — OPT-IN sync of `client_leads` into a
  CRM the CLIENT owns (HubSpot, Pipedrive). **A client with no CRM connected sees zero
  change**, and our copy of the lead is always the record: capture stores the row and
  answers the customer BEFORE any CRM call (BackgroundTasks), so a broken CRM can never
  delay a form submit or lose an enquiry. `crm_service.VENDORS` is the only place a vendor
  is named — adding one is a single dict entry, no endpoint or dashboard change. Zoho is
  deliberately excluded (OAuth-only, not a paste-a-key card). Credentials reuse
  `client_agent.upsert_account` with the vendor in `account_id`, so switching vendors
  replaces the row instead of orphaning a key. Needs `migrations/2026-08-03-crm-sync.sql`.
  See `.claude/skills/crm/SKILL.md` and `HANDOFF-external-crm.md`.
- `core/landing_pages.py` + `core/landing_domains.py` + `agents/landing_page_agent.py` —
  in-code LANDING pages (lightweight, one offer, one form), deliberately NOT the WordPress
  site `website_agent` builds: no shared table, renderer or hosting path. All clients' pages
  are served by ONE route on this app (`/lp/{client_slug}/{page_slug}`) — never a hosting
  project per page. 3 included per client, **enforced server-side**; a 4th is blocked and
  priced by a human, never by code. **Creative pages (2026-11-07, `docs/LANDING_PAGES.md`
  §11):** the copy is structured, then `core/landing_creative` (opus, high effort, 64k tokens)
  designs a whole page into `content["html"]` on a new version, from `design-reference/`
  (manifest.json with niche/mood tags + `DESIGN_PLAYBOOK.md` + exemplar — few-shot, never
  copied). THE rail: every landing response carries `landing_pages.page_headers()` — CSP
  `sandbox` WITHOUT allow-same-origin (opaque origin, so the dashboard cookie is unreachable).
  Kill switch `LANDING_CREATIVE_HTML_ENABLED` (default ON → off = the fixed template, which is
  also the fallback on any failure). Generations logged as `landing_generation` activity +
  cost rows, shown in `/admin/landing/`. `tests/test_landing_creative.py`. **Owned + versioned (2026-11-01, `docs/LANDING_PAGES.md`)**: every write is a
  `landing_page_versions` row; only the client's `publish_landing_page` card (אורי's chat,
  preview link) puts a version live; one-tap revert; own counters + form anti-spam +
  Tag-Manager-only-on-their-verified-domain in `core/landing_tracking.py`; privacy/terms
  per page; admin `/admin/landing/` (`core/landing_admin.py`: takedown, cost per page,
  backup-first migration). Needs `migrations/2026-11-01-landing-own.sql`; degrades to the old
  behaviour until then. InstaWP is full websites only. `tests/test_landing_own.py`.
  **The whole lifecycle also runs from the chat (2026-11-02)**:
  - Cards: `create_landing_page` (a draft via THE builder `create_page(persona=)`, then the
    publish card in that same thread), `edit_landing_page`, `revert_landing_page`,
    `unpublish_landing_page`, `delete_landing_page`, `connect_landing_domain` and
    `check_landing_domain`.
  - An old team request asking for a page: `POST /api/team-requests/{id}/fulfil-landing`
    (admin, dry run by default), run with `scripts/fulfil_landing_request.sh`.
  - Guarded by `tests/test_landing_chat.py`.

  **Surgical edit (2026-11-10, `docs/LANDING_PAGES.md` §Surgical edit)**: a change in words to a
  DESIGNED page edits that page, through `landing_page_agent.change_page` and
  `landing_creative.surgical_edit`. One standard-tier call returns find/replace pairs on the current
  saved HTML. Each find must match exactly once, and the strict checks are in `check_edited`. It
  gets one retry, then ONE full rebuild, then a calm "עובדים על זה" plus an admin alert. A vague
  request gets one card with two `choices` (small edit / new design); an explicit "new design" goes
  straight to the rebuild. History lives in `content.revisions`, and stale fallback copy is marked
  `content.copy_stale`. No migration. Never send the playbook, exemplar or photos to the edit call,
  and never rebuild twice for one request. `tests/test_landing_edit.py`.

  See `.claude/skills/landing-pages/SKILL.md`.
- `core/connection_catalog.py` — connections onboarding through the chat (2026-11-01,
  `docs/CONNECTIONS_ONBOARDING.md`). Every dashboard connection card has exactly ONE "חבר"
  button → `POST /api/client/connect-chat` → the agent asks "יש לי חשבון / אין לי עדיין";
  "יש לי" runs the card's existing connect, "אין לי" gives sign-up (+ plan, one recommended
  plan, "paid directly to the vendor" for paid tiers) **from the `connection_catalog` table
  only** (no vendor URL in code; `connection_help.for_agent` reads it too). No usable link →
  human support. "סיימתי" verifies; not yet → ONE reminder (`GET /api/connections/reminders`,
  daily). Included tier shows nothing. Owner edits links at `/admin/connections/`. Needs
  `migrations/2026-11-01-connection-catalog.sql`. Don't add buttons next to a card's "חבר".
  `tests/test_connection_catalog.py`. **No connect loop (2026-11-22, client 27)**: `live_state`
  runs first: connected → "already connected", never the question; connected-but-blocked
  (TikTok without upload, dead grant, refused key) → the one blocker + the connect; already
  answered "יש לי" → never asked again, the blocker (`stuck_*`) + an alert; asked within
  `PROMPT_CAP_DAYS` and unanswered → the chips only. History is read from the chat thread
  itself (no new storage). All lines in 5 languages (`T`). `tests/test_specialist_scope.py`.
- `core/operating_costs.py` — uallak's OWN company-wide spend ("what am I actually
  spending"), admin-only. Distinct from `client_costs` (per-client AI usage, which this
  READS and never writes) and from `budget_agent` (ONE client's picture). **No provider we
  use exposes a readable billing API**, so every line is labelled by how its number was
  obtained — `measured` (real token counts × list rates), `derived` (live site count ×
  known rate), `manual` (typed, with a last-confirmed date that ages), `none` (genuinely
  free). An unfilled manual row shows "not set", never ₪0. Adding a service = one dict in
  `SERVICES`; only `manual` rows are ever writable. Needs
  `migrations/2026-08-03-operating-costs.sql`; degrades honestly until it runs. See
  `HANDOFF-operating-costs.md`.
- `core/anthropic_credits.py` + `dashboard/assets/credits-widget.js` — the owner's Claude credits
  indicator on every admin page (admin session only, never a client page): measured Claude spend from
  `client_costs` (rows with token counts / web searches — no Anthropic call, no key) vs. the balance
  the owner types after a top-up (`anthropic_credit_balances`,
  `migrations/2026-11-09-anthropic-credits.sql`); remaining, 24 h / 7 d, burn, days left,
  green/yellow/red (thresholds in app_settings), ONE notice per crossing (alerts + email to
  ADMIN_EMAIL, hourly job `credits-check`), audit rows source `credits`. Warn only — never stops an
  agent. The Console is the source of truth. `docs/ANTHROPIC-CREDITS.md`.
- **Client chat turns (2026-11-09, `docs/CHAT-TURNS.md`)**: `core/chat_turns` — ONE turn at a time
  per client × channel (thread lock + `chat_turn_locks` lease), a collection window
  (`chat_collect_window_seconds`, default 3, 0 = off) that answers consecutive messages as one,
  `covered` responses (no second bubble) and ONE restart when a message arrives mid-turn with no
  card yet. `core/chat_timing` — per-message stages (queue/guard/context/model/post) + every Claude
  call (timed in claude_json), `chat_turn_timings`, `/admin/models/`. MEASUREMENT ONLY — never add
  min instances without asking. `core/explicit_instruction` → payload `explicit_instruction` (act,
  no content questions; youtube_metadata never asks). `core/frustration` — free rules on every
  turn (`client_frustrated` → empathy + one next step, never "the team", never the alert), Haiku
  confirmation in the background only when flagged (`claude_frustration`), ONE
  `client_frustration_alerts` row per incident, email to ADMIN_EMAIL + the admin bell
  (`dashboard/assets/frustration-widget.js`). Migration
  `migrations/2026-11-09-chat-timing-frustration.sql`. `tests/test_chat_turns.py`.
- **Client chat speed (2026-11-11, `docs/CHAT-SPEED.md`)**: `core/chat_route.classify` sorts each
  message by RULES into simple (thanks/hi → haiku, NO account reads, last 4 messages, anything it
  proposes is stripped in code) / read (short question → sonnet) / work (any do/change/publish/
  spend/connect, a "yes", frustration, long, unclear → opus). Doubt goes UP, never down. Full turns
  read every context source AT ONCE (`core/parallel.gather`, contextvars kept; `@single_flight` on
  the Google/Meta/website readers), and `client_state.snapshot` runs its `SECTIONS` in parallel —
  no read deadline (a proposal, not built). Route + message length ride in the timing row's
  `stages.flags` (no migration) → `/admin/models/` groups. Dashboard: one calm text line after
  15 s of typing. Read-only 48 h report: `scripts/chat_timing_report.sql`. `tests/test_chat_speed.py`.
  **Second pass (2026-11-15):** `core/chat_prewarm` — the dashboard calls
  `POST /api/client-chat/prewarm` when the client focuses / types in a chat box, and the turn's
  context reads (same readers, no model, no write, 1 per 90 s per client, setting
  `chat_prewarm_enabled`) run THEN. `core/task_eta` — MEASURED "about 2 minutes" in 5 languages
  (median of real runs, ≥5 samples, else no number): appended to a running card's progress text
  and served to the chat's long-wait line (`GET /api/client-chat/pace`). Never show an estimate
  that is not measured. `tests/test_task_eta.py`.
- **Dashboard warm-up (2026-11-10, `docs/WARMUP.md`)**: `dashboard/assets/warmup.js` (client dashboard +
  every admin page) pings `GET /api/warmup/` (`core/warmup`: in memory only — no Supabase/Drive/model,
  30/min per IP, returns the Cloud Run `K_REVISION`) on load, every `warmup_interval_seconds` (admin
  setting, default 240) while the tab is visible, and on return; a new version reloads the page only
  when idle (no focused field, no textarea draft, `window.__uallakBusy` = 0), once per version.
  Page-driven ONLY: never min instances, --no-cpu-throttling, a Cloud Run change or a scheduler job.
- **Agent life (2026-11-15, `docs/AGENT-LIFE.md`)**: `dashboard/assets/agent-life.js` + `.css`,
  client dashboard only, deferred. Idle motions on the standing figures of minimised chat windows
  (one at a time, random figure / motion / 4–10 s pause, CSS transforms only, a class added and
  removed) — NEVER while a chat window is open, a reply is pending or the client typed in the last
  6 s. ONE confetti + balloon burst per finished task (`celebrateTask` in `finishActionCard` /
  `decideAction`; the key is remembered before drawing). Nothing under `prefers-reduced-motion`,
  on a hidden tab, or when switched off ("אזור אישי", localStorage `uallak_life`). No library, no
  loop between motions, no DOM move. `tests/test_agent_life.py` (runs the script in Node).
  **Pose frames (2026-11-22, אורי ONLY, a test):** drawn poses (`dashboard/assets/agents/uri/`,
  124 KB, loaded only when his figure stands visible) cross-faded in sequences back to today's
  picture (`POSES` in the script); wave = arrival only. Admin setting `uri_pose_frames_enabled`
  (default ON; off / `?poses=off` / a failed frame = the layered rig). New sets:
  `scripts/normalize_pose_frames.ps1` → `scripts/pack_pose_frames.js` (docs/AGENT-LIFE.md §Pose frames).
- **Onboarding hub (2026-11-15, `docs/ONBOARDING-UI.md`)**: the connections guide on the client
  dashboard is a compact hub — progress ring, one chip per REQUIRED step, ONE next action — and
  the connection cards are GROUPED (next / after that / connected ✓ / more), the last two folded
  behind one tap. What is required still comes ONLY from `client_journey.connection_status`; the
  page draws it. Cards are never moved: `layoutConnCards` sets `data-ob` and CSS `order` groups
  them; a package that can't be read = no hub, no grouping (the plain grid). **Anything that
  scrolls the client to a connection card must call `connReveal(el)` first** (a folded card must
  never be a dead end). The journey track is one summary line with the full track on request. A
  completed step = ring pulse + one line + the one-per-key burst. `tests/test_onboarding_ui.py`.
- **Branding (2026-11-15, `docs/BRANDING.md`)**: ליאור's "how would your business look" flow.
  `core/brand_mockups` draws the mockups (logo, card, sign, flyer, poster, website mockup) as SVG
  IN CODE — never an image model, never text inside a generated image; the page is rebuilt from
  the stored concept and served under a script-less sandbox CSP. `core/branding`: 5 free attempts,
  ONE model call per attempt capped BEFORE the call (`ATTEMPT_COST_CAP_ILS`), cost on the attempt
  + in client_costs, approval → the BRAND KIT (`kit_for_prompt` / `kit_palette_list` are its only
  readers: media_agent, landing_creative), production quote = our cost × 2 on a client card.
  `EXTRA_ATTEMPT_CHARGE_ENABLED` is OFF — charging per attempt is a new billing mechanism and the
  owner's decision; past the free attempts nothing runs. Cards in `core/branding_actions`
  (registered into ACTIONS). Agent rules: `support_agent.STUDIO_RULE` (also: a live site is never
  redesigned by the system — human hands only, no automatic price). app_settings `branding:<id>`
  + `brand_kit:<id>`, cleared with the client. Client entry (2026-11-16): home hero + Lior's 🎨 header button + the Media button → ONE studio
  (`openBrandStudio`, gallery / reject / cards via `POST /api/client/branding/card`); a package
  without branding gets ONE `upgrade_to_branding` card; an internal account is read from its package like anyone
  (2026-12-05: the bypass in `branding.coverage` is removed - branding is ticked on the admin card).
  `tests/test_branding.py`.
- **Home focus (2026-11-16, `docs/HOME-FOCUS.md`)**: `core/home_focus` — agent invitation cards
  (branding-banner style, ≤3, only real services not started, a package that can't be read = none),
  ONE prerequisites check per job (`SERVICES[...]["needs"]`) for cards AND chat (payload
  `prerequisites`, PREREQUISITES part of `support_agent.STUDIO_RULE`): missing connections → the
  agent's calm "connect first" line + one connect button each, request kept in `invite_resume:<id>`
  and handed back once. New clients see ONLY the first three tasks (connect, deep characterisation,
  3-month goals; `onboarding()`), the idea feed waits. `core/quarter_goals` + card
  `agree_quarter_goals`: the goal path on home, measured or labelled, never a promise; organic works
  only on the agreed keywords. `tests/test_home_focus.py`.
- **The deep characterization ("איפיון עמוק"), rebuilt 2026-12-06 (the owner, after running it as client 27). This entry
  SUPERSEDES what older entries say about the interview, the three home tasks, `record_target_inputs` and the financial
  answers.** THE RULE, in `manager_identity.MANAGER_VOICE` and `governance.WIRING_RULE`: (1) reading, measuring,
  researching and preparing are INSIDE what the client bought - done and reported, never asked for; (2) a real choice of
  direction (phrases, goals) is the client's; (3) anything that changes a client asset or leaves the system always waits
  for his yes. In code:
  - `agent_actions.IN_PACKAGE` (the organic research, the SEO report, the competitor digest, the Google strategy and
    report): `propose()` stores the row RUNNING (`decided_by="system"`), starts it, and the reply says it STARTED
    (`started` / `IN_PACKAGE_STARTED`). Never two runs of one. A new research/prepare action joins the set; an action
    that publishes, sends, spends or decides NEVER does.
  - THE DEEP CHARACTERIZATION IS A BUSINESS CONSULTANT'S CONVERSATION (2026-12-07, `agents/interview_agent`): the business
  before the website (`site_role` first), then strengths, past advertising, reviews, logo, media, social, the owner's
  involvement, and only then money. `CONSULT_FIELDS` are kept as the owner's words like `BUSINESS_FIELDS`. Length is
  NOT capped. The standard for the client's whole first hour: someone else is flying - plain words, comfort over
  showing power.
  - `core/google_reviews.py` = reviews are CHECKED, never asked: Places (Text Search ids only + Place Details at the
    Atmosphere tier), matched by the client's own site, read LIVE on the turn that speaks of them. ONLY the place id is
    stored (`google_place:<id>`); the reviews AND our conclusion from them are not (Places policies). Check:
    `bash scripts/reviews_check.sh 27`.
  - The opening STARTS the in-package phrase research (`OPENING_WORK`, `characterization_hold.working`); the rule of
    2026-12-06 still holds: no card, approval or offer reaches the client while the conversation lasts.
  - Organic: nothing before the budget is on file; after it a human sentence, no count, no position, no timeline (the
    cost of a phrase is not measured yet).
  - `core/report_viewing.py` = the manager is reachable ON the report: the page's report viewer frames the report
    (still sandboxed, no script) and each chat message carries `viewing`; only KINDS, only the session client's data.
- `core/prescan.py` = WE LOOK BEFORE WE ASK: store + products, site + pages, Search Console queries, Analytics
    traffic, ad spend, connections (quick, bounded, in threads) and a web search of the market (behind the page only).
    Stored `prescan:<id>`, 24 h. Reads only; the paid research stays AFTER the conversation. Every number the manager
    says in the characterization must stand in it (`unsupported_numbers`) or the turn is sent in fixed words.
  - `agents/interview_agent.py`: WHAT TO ASK IS DECIDED IN CODE (`open_questions`, from what is on file: the sales chat
    imported once by `import_sales_chat`, captured fields, recorded figures, the brief). One short question a turn; a
    question is asked at most `MAX_ASKS` times. It ENDS ON CONTENT (the open list is empty) - never on a number of
    turns; "I have no time" pauses, it does not mark. Fields carry a basis: `stated_by_owner` > `sales_chat` >
    `confirmed_by_owner` (OUR finding, stored ONLY when the sentence stood in the manager's previous message and the
    client answered it; an unconfirmed finding is never stored; owner-stated always wins). Figures the client states
    are recorded from his own message (`store_inputs`, a number must stand in what he wrote) - NO card per answer; the
    manager's chat does the same through the field `target_inputs_heard`. `record_target_inputs` is only for
    correcting a figure on record. Competitors are not asked here.
  - THE GOALS ARE THE LAST ACT and are offered BY CODE (`quarter_goals_actions.offer`: starts the research, asks the ONE
    missing question, or shows the goals card) at the end of the characterization, after the phrases are approved
    (`"then"` on the card + `next_card`) and after the last missing figure. No text may tell a client to type a word
    to continue. `target_inputs.next_question_text` = ONE question, never a list of what is missing.
  - `client_knowledge`: the sales chat's financial answers are KNOWN, under `figures_they_gave_us_in_the_sales_chat`
    (never asked again, never recited, never commented on); `characterization` = the owner's words,
    `characterization_confirmed` = our confirmed findings. The sales chat asks `area_served`, `different`,
    `price_positioning` (frontend + `question_filter` + `SALES_ANSWER_FIELDS` stay in step).
  - Home: TWO tasks (connect; "איפיון עמוק עם {name}"), the goals shown in the second row until agreed.
  - Run it again for one client: `bash scripts/characterization_reset.sh ID [run] [goals] [cold]`
    (`intake_reset.run(mode="characterization")`, also on `/admin/connections/`): clears ONLY the characterised mark,
    captured answers, `target_inputs:<id>`, `characterization:<id>`, `prescan:<id>` and the manager's open
    characterization item; `goals` and `cold` (the brief's figures are asked again, the brief is NOT changed -
    `ignores_brief`, ended by `cold_start_over`) are opt-ins. Never a connection, key or chosen property (compared
    before and after). The client is shown credits only - never a currency - and is told nothing about cost.
  `tests/test_deep_characterization.py`, `tests/test_intake_reset.py`. Never run live.
- **The deep characterization is a clean conversation (2026-12-06, `core/characterization_hold.py`)**: from the moment
  the client opens it until it ends, NO card, approval request or offer reaches him from any source - enforced at the
  choke points, not in prompts: `agent_actions.propose` (an ordinary card is stored and NOT returned: `{"held": True}`;
  in-package / runs-on-ask work is not started and is asked again afterwards), `agent_actions.open_cards` (lists nothing
  for the client), `client_agent.log_communication` (a message of ours for the manager's thread `dashboard_chat` is kept
  and written afterwards; the conversation's own turns and an answer to the client's own message run inside
  `passing()`). `release()` at the end or on a pause; the hold LAPSES after `MAX_IDLE_HOURS` (24) without a turn so an
  abandoned conversation never freezes an account. A new sender into the manager's thread needs nothing; a new way to
  show a client a card must go through `propose` / `open_cards`. `tests/test_characterization_hold.py`.
- **The characterization is a conversation or it did not happen (2026-12-06, client 27)**: `interview_agent.still_open`
  - with nothing left to ask and no turn of the client yet, the one open thing is `PICTURE` (the manager says the
  picture he holds and asks if it is right); the mark is NEVER written on the opening turn. A click on the home task
  sends `resume` and always gets the next question in the thread (fixed words, no model); the page's own start on load
  does not. The home task is redrawn only on the server's `characterised`.
- **No target before its inputs (2026-11-28, governance §5, `core/target_inputs.py`)**: no target,
  budget split or strategy is proposed while a required input is missing (monthly budget, what is
  sold and at what margin, what counts as a result, the measured 30 days, constraints) — the goals
  card and the Google strategy card answer with what is missing instead of a card; the client's
  answers are kept by `record_target_inputs` (store `target_inputs:<id>`). Every number on the
  goals card carries a basis (`basis_line` raises on a bare one). A thin baseline
  (`MIN_BASELINE_RESULTS` = 5 results of the client's own kind in 30 days, or no ad spend) gets a
  learning period, never a softer number. `tests/test_target_inputs.py`.
- **Is anything measured? (2026-11-28, `core/conversion_measurement.py`)**: the Google Ads account's
  conversion actions are READ and stored (`conversion_measurement:<id>`): `measuring` /
  `configured_silent` / `not_measured`, plus `unknown` when unreadable or older than 36h. A zero is
  never "no results" unless the state is `measuring`. HARD GATE `require_measuring` at the
  optimisation cycle, the keyword lever and `_apply` (holds in live mode); the zero-conversion alert
  becomes "money out, nothing measured" in `not_measured`; the state is on the Google page and on
  `/admin/connections/`; site tags with no imported conversion action = `tags_present_import_missing`.
  `get_forecast` reads the budget an existing client recorded (`record_target_inputs`), and that click
  calls `set_performance_goal` (refuses by name: inputs missing / account not measuring).
  `connection_catalog.NOT_BUILT` (merchant_center, creatomate, uppbeat) is never offered.
  `tests/test_conversion_measurement.py`.
- **The CLIENT approves the brief; "decide" means something (2026-11-28, governance §1, `core/brief_approval.py`)**: a
  draft is INFORMATION (every agent reads it), approval is AUTHORITY, and work is never blocked on approval.
  `brand_brief.approve(grant=)` is called only from `brief_approval`: the client's click on the branding page
  (`POST /api/client/brand-identity/approve`, not in READ_ENDPOINTS), or the owner ON BEHALF only when the client was
  asked (`present_due`, once, after the characterisation) and stayed silent 24 h — recorded as `owner_on_behalf` and
  said on the client's page. `brand_brief.granted()` is what `governance.authority` reads: a brief approved before this
  rule (by the manager / a migrated file, client 27 included) is "approved" with NO grant → authority "ask" until the
  client approves. Switch `client_settings.publish_without_item_approval` (OFF for everyone): with it on + the grant +
  a weekly plan the CLIENT approved, `content_team._queue_for_approval` approves the plan's items without a second
  approval (`governance.plan_is_approval`; flagged items always wait; a staff-approved plan never counts). It APPROVES
  only — there is still no automatic publisher (`AUTO_PUBLISH` False, no publish call). `tests/test_brief_approval.py`.
- **The domain layer, first slice (2026-11-28, `docs/DOMAIN-LAYER.md`)**: how a TRADE works in a PLACE, between the craft
  files and the brand brief. `core/domain_file`: the fixed `QUESTIONS`, shared files keyed trade x country (x city; country
  lines inherit down, city lines do not), every line with marking / source / date / admitting rule and its own expiry,
  `coverage()` says how thin it is. **THE POOLING WALL — the owner's ruling, do not change without asking:** `admit()` is the
  ONLY writer of a shared file and takes three rules only (`public_research` = a URL the search returned, `trade_general` =
  inferred and no money figure, `aggregate` = 5+ distinct clients counted in code); `core/domain_research` is its only caller
  and is given a trade and a place, nothing about a client; neither may import anything that reads a client's account.
  `tests/test_domain_pooling_wall.py` is that guarantee, not a style rule. Nothing from a client's account (search terms,
  deals, performance) feeds the shared file yet. `core/domain_key`: the client's key, proposed by one model call, used by
  nothing until approved on `/admin/connections/` (setting `auto_approve_key`, off); the approval runs ONE web-search pass
  (a file younger than 90 days = no search). Agents: `client_knowledge` `trade_knowledge` (never the internal price lines)
  and the Google strategy's `trade_knowledge_internal`. Competitors stay in `competitor_research`. Never run live.
- **Intake times, measured and enforced (2026-11-28, `core/intake_sla.py`)**: every proposal build is timed around the ONE
  call in `/api/onboarding` (app_settings `intake_sla`); brief draft and approval times are READ from the brief's own
  record. Owner alerts, once each: a build past `PROPOSAL_ALERT_SECONDS` (240) or never back, a draft not created within
  the hour, a draft waiting for approval more than a day (`sweep()` on the minute tick, at most every 10 min). Admin read
  `GET /api/admin/intake-times` on `/admin/connections/`, each figure with its sample count. The landing page's "72" is
  NOT changed until Google's review closes — then it is written from these numbers. `tests/test_intake_sla.py`.
- **Characterisation run again (2026-11-28, `core/intake_reset.py`)**: `/admin/connections/` → "אפיון מחדש". `plan()`
  reads only (what would be deleted / kept, whether the interview can open); `run()` needs the typed phrase, copies every
  removed row into `intake_reset:<id>` FIRST, and removes ONLY the characterised mark, the earlier run's captured facts,
  the agreed goals and an open goals card (the sales lead only when asked). It has no write to connections, keys, the
  brand brief, folders, media, poses or references — do not add one. After a reset the interview reads only what was said
  since (`_reset_since`), and an interview answer never overwrites an approved brief or an existing `never_say` (admin
  alert with the proposed text). The goals card reports a sales business in sales, never enquiries (`_counts_sales`);
  `audit()` lists agreed targets that contradict the client's stated result. `tests/test_intake_reset.py`.
- **The two search reports (2026-11-29, `core/search_reports.py`)**: what people typed
  (`search_term_view`, search campaigns only) as a DECISION list — exclude / add candidates that exist
  ONLY while the account is `measuring` — and impression share per campaign, NEVER one number: lost to
  budget vs lost to rank, with the action of whichever leads (more budget is never attached to a
  rank-led loss, nor before the account measures). Performance Max: no typed-searches list and no
  share shown as zero — said. Two operations a read, in the daily scan after the measurement state.
  On the Google page, in the strategy payload (Yoav decides each candidate → fills the excluded list),
  in the monthly report. Words: `client_speech` rows `search_terms`, `impression_share`,
  `lost_budget`, `lost_rank`. Craft rules: `knowledge/paid-media-craft.md` §4.1.
  `tests/test_search_reports.py`.
- **A claim about the state of the world is guarded like a claim about money (2026-12-05, `core/state_claims.py`)**:
  anything the model asserts about what is live, running or online gets the same treatment as anything it asserts
  about a price. We protected the price and left reality unguarded: the manager's own opening told client 27 "the
  site is live and the Google and Meta campaigns are running" with no campaign in the account - composed from what
  was BOUGHT, CONNECTED and PLANNED. A false claim about a client's own business is the more damaging of the two.
  Every message we write UNPROMPTED (the manager's opening, the morning briefing, the login moment, a feature announcement - a new one joins
  them) gives the model `seen_now` (`seen` -> `block`: the two campaign lists and the website, read through
  client_state's own cache; unreadable = not known = may not be claimed; a site is `live` only when ONE real anonymous
  visit to its home page answers below 400 just now - connected-but-down, a timeout or a failed check = not live), appends `state_claims.RULE`, and passes the
  text through `guard`: a sentence saying a campaign runs or a site is live with nothing seen behind it is REMOVED
  (never rewritten; nothing left = the caller's fixed line) and the owner hears once (`report`). The check is a net of
  word patterns in five languages, measured not trusted. **A label says what its fact proves and no more:** every
  campaign is created PAUSED, so `campaign_created` is not "launched" - `client_journey.campaign_on` (we switched one
  on, or the platform lists one running) is the ONE answer for the milestone, the chats' `milestones_reached` and the
  home page's "already started". `tests/test_state_claims.py`.
- **A place we name is a place the client reaches in one tap (2026-12-05, `core/destinations.py`, docs/DESTINATIONS.md)**:
  `REGISTRY` is the ONE list of places a client can be sent to (view, section, the dashboard's translation key of the
  on-screen name; a test reads the page and fails on a view, element or name that differs). A message that sends the
  client somewhere carries `destinations.mark(key)`; `dashboard/assets/take-me.js` draws the "קח אותי" button + a link
  with the on-screen name and shows the place in the same page (the organic report opens itself, in a sandboxed frame).
  Naming a place is a STATE CLAIM: `destinations.outbound` runs after the model on the chat reply and inside
  `log_communication` for `dashboard_chat*` - a real name gets its button, a known wrong name (`ALIASES`) is replaced by
  the registry's, an invented place is removed, the owner hears once per case. Never write a place name into a server
  line or a prompt: add the place to the registry and carry its mark. `tests/test_destinations.py`.
- **How Uri works (2026-12-05, `docs/SEO-METHOD.md` IS the method — when the code disagrees, the document wins)**:
  `core/seo_method` = the understanding layers, in order: asset (every host of the client, page inventory with role + one
  topic, cannibalisation, `CAPABILITIES` = what the system can change on the site, by platform) → business (picture +
  ranked audience HYPOTHESES, each with one line of evidence; order data as aggregates only, never a person) → demand
  (seeds per audience → Keyword Planner; close variants sharing a volume merged; topics with one intent; unmeasured
  dropped and listed) → arena (read from the STORED audit, never a new paid read) → strategy (one topic one page;
  defend / quick wins / new territory; 90-day plan marked system / needs approval / cannot). Store `seo_research:<id>`;
  `strategy.internal` (goals + buffer) is the owner's only — no client view reads it. `core/seo_review` is the SECOND
  agent: seven checks in code + one signature call; not signed = not released (an audit goes to `seo_audit_held:<id>`,
  no client is told) + owner alert; a review that could not run did not pass. Platforms and marketplaces are never
  competitors (`seo_audit.comparable`), the client's other hosts neither. An audience reaches other agents only once
  the client confirmed it (`client_knowledge` `confirmed_audiences`). Owner: `scripts/seo_research.sh ID [run]`.
  Never run live. `tests/test_seo_method.py`.
  **The research rules of 2026-12-05 (the owner, after the first run for client 27):** a candidate is DROPPED only when a
  volume was MEASURED below `MIN_VOLUME`; not returned / failed / not sent by our ceiling = `not_measured` (listed with
  what Keyword Planner did, asked again next run, never zero). Seeds go to the ideas call `IDEAS_SEEDS` (5) at a time -
  `google_ads_agent.keyword_ideas` CUTS a longer list - and every seed and known phrase is then read by name.
  `known_phrases` (agreed + the audit's agreed/found) are seeds and ALWAYS stand in a topic (never cut, never "not
  fitting"). WHAT THE OWNER STATED OUTRANKS WHAT URI INFERS: an audience tied to a `[stated]` line of the brief is
  `stated_by_owner`, ranked above every hypothesis (`clean_audiences`). The site's orders are not all the sales
  (`sales_seen`: site orders + sales reported off-site; the visible share is "unknown" unless stated). An audience with
  no phrase is reported `no_demand_found` with what was tried. A HELD audit gives no position: groups are "not
  determined", arenas not measured (`audit_facts` keeps only the crawl, page checks and phrase volumes). The plan opens
  with the technical fixes FOUND (`technical_actions`), every action names its topic and page, an empty section says
  why. ONE host list: `seo_method.client_hosts` (audit, comparison, research). `run` answers at once
  (`start_run` -> `_hand_over` -> `/work`), stores stage by stage, refuses a second run in flight; free
  `/status`; `scripts/seo_research.sh ID run|status|dropped [ask]|cost`.
  **The position matcher looks for EVERY host of the client** (`seo_audit.apply_hosts`; client 27's audit of 2026-12-04
  stored not-found for phrases the site ranks for, and listed its own platform address as another site): a name-sharing
  host counts only when a real visit ties it to the main domain; two hosts in the results = `technical.two_hosts`. A
  `found` phrase stored as not ranking fails the review. First-page counts stand on phrases with a measured volume;
  one platform's subdomains are one row. Owner diagnosis, reads only: `scripts/seo_audit_raw.sh ID`. The dashboard
  never starts a new report on one click when the last audit is under 7 days old. `tests/test_seo_two_hosts.py`.
  **POSITION = the place among the ORGANIC results** (vendor `rank_group`); the place among all elements is kept as
  `absolute`, never reported as the position (until 2026-12-05 it was, hence holes in stored lists). ONE matcher:
  `seo_audit.locate` (audit, live check, comparison). Every results read sends device + search-engine domain
  (`dataforseo_connector.SERP_DEVICE` / `SERP_SE_DOMAIN`), live and queued the same. Another host of the client above
  its main domain = `technical.two_hosts.outranks_main`, first action of the plan. `core/serp_compare` = the owner's
  small paid comparison (live 10 / queued 10 / queued 100, every element; `scripts/serp_compare.sh`), NOT YET RUN LIVE.
  `tests/test_serp_compare.py`.
  **NO WAY OF READING POSITIONS IS PROVEN RELIABLE AND ONE READ CANNOT BE TRUSTED (2026-12-05, docs/SEO-METHOD.md:
  the same checked address at the same time returned different pages, whatever the way) - never write that one is.**
  EVERY phrase is read `READS_PER_PHRASE` (3) times, spread over the run (`READ_GAP_MINUTES`), all stored on the row
  (`reads`); `seo_audit.decide`: two reads with the same first-five organic hosts (as a set) = the median of the
  places they found the client; none agree = `unstable`, no position, `audit.unstable_phrases` + owner alert. Every
  single read passes `seo_audit.suspect_reason` (most first organic results = subdomains of one site, or titles not
  in the phrase's script): a SUSPECT read never counts toward agreement (`audit.suspect_reads`). The old two-phrase
  agreement check between the ways is gone. Search Console as a second source is
  DESIGNED in docs/SEO-METHOD.md, not built. THE CAUSE by the vendor's support: POISONED result pages; every results
  read sends `resolve_poisoned_results` (`dataforseo_connector._task("serp")`, + one results page of cost per read;
  restored results carry `from_web`). It replaces none of the above.
  **AN AUDIT READS POSITIONS LIVE by default (2026-12-05).** Setting `seo_audit_position_mode` live|queued (default
  live), `seo_audit_live_depth` auto|10|20|30|100 (the depth of the ONE deeper read; auto = first audit 100, later 30). THE SHAPE:
  the three deciding reads are `AGREE_DEPTH` (10) deep; only a phrase decided "not in the first ten" gets one deeper
  read, and a place it finds is `state: approximate` (single read, no `position`) - never a decided position. Live = nothing read at sending; `read_live` reads look by look in
  `seo-audit-collect` (LIVE_STAGE_SECONDS, at least one a look) and the finishing stage is a LATER look. A live read
  sends `resolve_goto_urls` (verified in the vendor's docs; free) and a still-wrapped link is named by its displayed
  address. An audit with no
  `position_mode` (all before this date) or one the owner held (`seo_audit.hold`, `scripts/seo_audit_hold.sh`) is HELD:
  `held_reason` - no client view, no `prompt_block`, no content-plan positions, no research arena. Never run live.
- **A client page never waits for a third party (2026-12-05, docs/PAGE-SPEED.md)**: `core/stored_read.read` returns the
  last value with the time it was read and refreshes ONCE behind the page (memory only; no value yet = `not_measured`,
  never a guess; a failed refresh keeps the old value under its OLD time). The page draws that time in Israel time
  beside the value (`storedLine`) - a stored value is never shown as live. Used by the subscription status + charges
  and the whole Performance page; flows that ACT on a subscription still read live. A new page-load route that needs
  a vendor goes through it, and is a plain `def` when it blocks. `core/request_timing` times every `/api/` request
  (owner table: `scripts/page_speed_report.sh`; event-loop lateness beside it). Measurement only - deploy flags stay
  the owner's. `tests/test_stored_read.py`, `tests/test_request_timing.py`.
- **The organic report in the approved design (2026-12-05, docs/SEO-AUDIT.md §The report in the approved design)**:
  `core/organic_report` = the data and the rules (stored rows only), `core/organic_report_page` = the page; the drawings
  come from `docs/design/organic-report-design.html` at run time (do not move or delete that file). It replaces the old
  report only behind the admin setting `organic_report_design_enabled` (OFF — the owner's call); the forecast is drawn
  for a client only with the client setting `organic_report_forecast` (OFF). Never an invented source address, never a
  [slot] of the design, never a stage name, never a number of articles a week. Owner preview:
  `scripts/organic_report_preview.sh ID page [held]`. `tests/test_organic_report.py`.
- **Four reports, one base (2026-12-07, `docs/REPORTS.md`)**: SEO (אורי, built), Google Ads (יואב), social (מאיה), business
  (ג'וני) - the last three RECORDED, not built. A channel report stays inside its channel; only the business report spans;
  every report's header says which report it is and what it covers, and every report reads the characterization.
  `core/report_base.py` is THE shared look (palette, fonts, 880 px, cards, agent cards, headline row, tables, print, the
  page policy): it holds no copy and knows no motif - a report passes its own (`motif_css` / `motif_defs` / `motif_side`;
  the organic one is the vine from the design file). Never copy the shell into a second report. The designed organic page
  serves the clients in the admin setting `organic_report_design_client_ids` (default 27; the old renderer stays behind
  it), the forecast those in `organic_report_forecast_client_ids`. Uri's research reads the characterization
  (`seo_method.characterization_lines` = stated lines; rule C: the buyer is not always the user, `buys_for`) and the
  report's proposal half shows each audience's measured phrases by occasion / recipient / intent
  (`organic_report.BUYER_KINDS`) - only after the research runs again and is signed. `tests/test_report_base.py`.
- **The "no site" track of Uri's method (2026-12-05, docs/SEO-METHOD.md §The four starting points)**: `core/seo_newsite`
  classifies every client A (no site) / B (writable site) / C (site we cannot write to) / D (new site) / unknown, from
  evidence, never a form. A and D: the characterization gate (the owner's verbatim words; REQUIRED = what is sold, to
  whom, area served - "the whole country" is an area; price range, what is different and named competitors only HELP:
  the research runs and lists them missing. Stopped by the gate = the account manager opens the characterization
  himself, `manager_initiative.characterization_owed`, owner alerted after 24 h. The six are collected by the interview
  and the manager's chat as fields in the owner's own words, `interview_agent.BUSINESS_FIELDS`. A business type is
  NEVER inferred from absence, and a dry run keeps the real one), presence inventory, the newcomer's arena with ENTRY DIFFICULTY, competitor crawls (50 pages), the field picture,
  the build plan in waves, the strategy sized to the package, and goals a new site may have (`check_goal`: a first-page
  goal for entry difficulty 3+ is rejected). Never a position for a client with no site, never a price from Uri, never a
  site promised outside the package ("requires a site service"). `core/seo_cycle` = the three-month cycle for every
  client (the review is stored for the owner; the job, the release and the announcement are NOT wired).
  `organic_report.proposal_view` = the data of the proposal (no position, no forecast; only after the reviewer signs).
  Owner's dry run: `scripts/seo_research.sh ID run as_new` (stored apart in `seo_newsite_dry:`). Uri's prompts are NOT
  wired to any of it. `tests/test_seo_newsite.py`, `tests/test_seo_cycle.py`.
- **No invented number before purchase (2026-11-28, `core/sales_truth.py`)**: uallak holds NO market
  or industry data, so the sales chat cannot state one. `market_reality` and `kpis` no longer exist on
  a proposal; `sales_truth.enforce` (last step of `qa_agent_content._enforce_invariants`, both ship
  paths, and the upgrade proposal) removes every sentence whose number has no basis (`package` = our
  price list / package contents, `prospect` = a figure they gave, said as theirs) and every market
  norm said in words. The first period (30-day learning period), what we measure and the prospect's
  own figures are FIXED words in 5 languages, not the model's. `guard_reply` / `guard_reaction` cover
  the closer and the one-line reaction; `stored()` keeps old proposals' invented numbers away from the
  agents and the email. A client who counts SALES gets `sales_30d` (paid orders) as the result target,
  never an enquiries target. `tests/test_sales_truth.py`.
- **No vendor names to clients (2026-11-16, `docs/VENDOR-NAMES.md`)**: `core/vendor_names` is THE
  list + plain words; backstops on every model text that reaches a client (chat, idea cards,
  client cards, proposal QA, weekly plan, briefing/interview posts), never on links. Allow-list:
  connection help/sign-up, ownership, legal, admin. `tests/test_vendor_names.py` fails on a name in
  client-facing text.
- **Organic SEO report (2026-11-15, `docs/SEO-REPORT.md`)**: `core/seo_report` — site state,
  keyword opportunities, backlink OPPORTUNITIES (site, type, score, why, what to do, outreach
  draft). **FREE, never priced, gated by the package** (`covered()`: no research or model call
  for a client without organic → the ONE `upgrade_to_organic` card, existing upgrade pricing).
  `clean()` runs after the model: paid links / exchanges / PBNs dropped, promised rankings
  removed, only sites the web search returned, vendors scrubbed. Sends nothing. Score =
  judgment only (labelled) unless `OPEN_PAGERANK_API_KEY` is set (`core/open_pagerank`,
  third-party domains only; a free key is bound to one IP and may be refused from Cloud Run).
  `core/dataforseo_connector` (docs/DATAFORSEO.md) is OFF for client work (admin setting `dataforseo_enabled` +
  the owner's login) — never switch it on without the owner. It SPENDS MONEY: every paid call passes
  `core/dataforseo_budget` first (fails CLOSED, `NotSent` before anything goes out, metered from the response's own
  `cost`; never worded as the vendor refusing — that is `Refused`, verbatim). **Hebrew search volumes stay with
  Google Keyword Planner** (`PLANNER_LANGUAGES`; `tests/test_dataforseo.py`). The sandbox returns dummy data and is
  reachable only through the owner's probe (`core/dataforseo_probe`, `scripts/dataforseo_probe.sh`).
- **The SEO audit (2026-12-03, `core/seo_audit.py`, docs/SEO-AUDIT.md)**: the product the paid connector serves; its ONLY
  input is the client id (never ask a client for a keyword, a domain or a competitor — the probe script is plumbing).
  Six parts (phrases, live positions, real page-one occupants beside the ones the client named, technical crawl, link
  gap, strategy). Every figure is `{state, value, source, at}` and a value exists only when `measured`; `not_sent` (our
  ceiling) and `refused` (their words) are never mixed; not found = `not_ranking`, never a position; Search Console
  figures are `not_connected`, never estimated. A strategy without a DATED abandon condition is refused; the internal
  time estimate never reaches a client view. Runs before organic targets (`organic_plan.audit_gate`), first run is the
  owner's (`scripts/seo_audit_run.sh`, setting `seo_audit_auto_start` off), monthly re-runs keep history; positions are read 100 deep. TWO STAGES: `start` posts the position reads to the vendor's queue, the job `seo-audit-collect` (5 min) collects and `_finish`es; an audit in flight (`seo_audit_pending:`) is NEVER read by a client view, and is closed 180 min after sending with what came back. A results row still wrapped in Google's redirect is nobody's (`dataforseo_connector.mark_wrapped`).
  **Measured for the redesigned report (2026-12-04, docs/SEO-AUDIT.md §Measured for the redesigned report):** twelve monthly
  volumes + paid click range (Keyword Planner, same call), the whole-site crawl (`site_crawl`, cap = client setting
  `seo_audit_crawl_max_pages`), mobile speed of home + 5 landing pages (`technical.speed_pages`), who stands above the
  site (`above`; `PLATFORMS` listed, never compared), link totals + 30 prospects with a quality signal. STORED ONLY — no
  client view reads them until the approved design arrives (a test fails otherwise). Every record carries `at_israel`
  (`stamp_israel`). The crawl and bulk endpoints are from the vendor's docs and have NOT run live. Read-only:
  `scripts/seo_audit_status.sh ID` (`flight_status`: stored rows only, never a send) and `scripts/article_cost.sh`
  (`cost_tracker.action_costs`: metered article drafts; no number when none is metered).
  `tests/test_seo_audit.py` (`--show` prints a sample). Cards in `core/seo_report_actions`; rule in
  `support_agent.STUDIO_RULE`; app_settings `seo_report:<id>`. `tests/test_seo_report.py`.
- **Content team (2026-11-15, `docs/CONTENT-TEAM.md`)**: מאיה + ליאור = ONE weekly plan
  (`core/content_team`, app_settings `content_plan:<id>`): `media_agent.plan_week` (brand kit +
  recent media files + channel modes in the prompt) → ONE card `approve_content_plan` for the
  whole week → `produce()` in the background via the existing media_agent functions. The
  Saturday run opens that card; per-item `client_suggestions` rows are only the fallback.
  **`AUTO_PUBLISH` is False everywhere and the module has NO publish call on purpose** — do not
  add one or flip it without the owner and a tested path; every item states its mode
  (`client_publishes` / `not_connected` / `library`). Chat entry: `build_content_plan` (any
  agent). Rules in `support_agent.STUDIO_RULE` (ONE TEAM: never send the client to another
  agent; inspiration is research only). `tests/test_content_team.py`.
  **A specific request is NOT the plan (2026-11-22)**: "3 posts, one reason each" →
  `produce_requested_content` (ONE card, `media_agent.generate_image/generate_video` per piece,
  Drive only, nothing published, tool missing → `connect_creative_tool`). `build_content_plan`
  only on an explicit plan/week ask.
- **Social tab = THE ONLY GATE to social media (2026-11-22, `docs/SOCIAL-QUEUE.md`)**: `core/social_queue`
  (app_settings `social_queue:<id>`, no migration). Everything heading to a social channel waits there for the owner:
  produced plan items (`content_team._queue_for_approval`), pieces from `produce_requested_content`, and any media
  video a send card is asked for. A send card is NOT opened for an unapproved file: `agent_actions._social_gate`
  queues it and replies where it waits. `social_queue.check()` runs inside `meta_content_agent.publish` (spec
  `queue_item` required), `tiktok_content_agent.begin_upload` and `youtube_content_agent.publish`, before any
  platform call. Admin routes and the verification demo included; there is no override. A new publisher must call it.
  ONE exception, the owner's: an AD video approved on its `prepare_campaign` card, which showed it (Paid media below).
  Approve (one or a batch; chat card `approve_social_items`), edit (an edit re-opens approval), reject with a reason
  (a line + a fix card in the PRODUCER's chat), download. Approved ≠ published: per channel `scheduled` / `one_tap`
  / `not_connected` / `drafts` / `private` / `done` from `channel_modes`. Today everything is a tap (no date job;
  AUTO_PUBLISH stays off). Admin read-only mirror in the Control Room. Tests that exercise send MECHANICS import
  `tests/social_gate_open.py`. `tests/test_social_queue.py`.
- **Agents as their own characters (2026-11-24, `docs/AGENT-CHARACTERS.md`)**: `core/agent_characters` —
  each agent's REFERENCE SET (up to 14 images, each https url + media/job id; notes) set by the admin in the
  `/admin/characters/` workspace (paste or upload via the documented POST /files/generate-upload-url; the
  whole set sent within the model's max, shared between characters; test poses on the real path → save to
  the library / discard / promote-with-warning; pose library with remove; the SAME test run on request from
  the media agent's chat, `generate_character_poses`, runs on the ask, ≤4, internal only, results +
  credits on the card, keep/discard there too — 2026-11-25), STORED in app_settings
  `agent_references` (+ `agent_pose_candidates`), with a durable copy in our Drive (uploads are temporary → re-uploaded after
  24 h). **No element list** — Higgsfield's REST API has none (the 052b1d6 call answered 405); nothing lists or
  re-reads. Brief fields `characters` + `character_mode` (composite = cut-out on a text slide under the text,
  pose library first; in_scene = the images in the model's documented `image_urls`, default
  `xai/grok-imagine-image-2.0` (≤10) or `alibaba/qwen-image-3/edit` (≤3), + the style clause; only VERIFIED
  paths in `CHARACTER_MODELS`, each with its own field/max/aspects, others refused; a model without the
  requested ratio gets its nearest and `fit_aspect` crops to a true 4:5, never clipping a cut-out; new paths
  only via `scripts/higgsfield_probe_paths.sh` → 422). No character video. No reference → "לא מוגדרת תמונת ייחוס עבור <agent>" in the production chat line. Runs on uallak's key
  `HIGGSFIELD_AGENTS_KEY`. **Pose approval is the CLIENT's, per client (2026-11-25, docs/AVATARS.md):** the client page
  "אווטרים" approves poses (one / all waiting / a drag selection) into app_settings `pose_approvals:<client_id>`; a post
  (`poses_for(client_id=)`) uses ONLY a pose that client approved — none = `NeedsApproval`: nothing generated in its place,
  alert + `character_needs_approval` on the card, and the pose is drawn in when they approve (`apply_approved_poses`). The
  admin's Keep only seeds. `tests/test_pose_approval.py`. The same page: "request new poses" of an agent (our key, ≤4 per
  request, arrive pending) and the BUSINESS's own characters (`core/business_avatars`, app_settings `business_avatars:<id>`: one
  generated face stored by us = the reference of every later pose, on the CLIENT's key; not cast in posts yet).
  `tests/test_business_avatars.py`.
- **Render manifest (2026-11-26, docs/RENDER-MANIFEST.md, knowledge/client-governance.md §8)**: every statement about a post is built
  from what the renderer DREW (`core/render_manifest`), never from the brief — the AI notice (`social_queue.true_flags`), the post
  card, what agents may say (`prompt_block` `drawn`), the production line (`post_pipeline.announce`). Declared in the brief and
  absent from the manifest = the card FAILS by name (design `missing`, production state `failed`, no approve, no files). Stage log
  `[character_trace]`. Tests never write under `data/` (`core/local_data`; the runner fails if they do). `tests/test_render_manifest.py`,
  `tests/test_local_data.py`.
- **Client governance (2026-11-26, docs/GOVERNANCE.md, knowledge/client-governance.md = POLICY)**: `core/governance` — the doctrine in
  every agent's prompt (`with_rules`); authority `decide` only on an APPROVED brief, else `ask`; every queue item stores `lane`
  (system | client) at creation and costs carry it — lanes are never blended and never inferred (older = "unrecorded"); targets count
  the system lane only; overrides logged via the chat field `override_log` with the line the client reads; weekly sync (job
  `governance-weekly-sync`, client's Thu/Fri/Sat evening, silent 24 h → owner alert + email, owner may approve on behalf, client 27
  exempt); credits by lane on the main page, package size = setting `package_credits`, NO gate. `tests/test_governance.py`.
- **Brand fonts (2026-11-26, docs/FONTS.md)**: the brief's typefaces are REAL fonts. `core/font_library` = bundled Rubik/Assistant +
  the Hebrew library (62 Google Fonts families) + a client's upload, one shape (`Face`). The library files are NOT in git or the build
  context (`assets/fonts/library/` ignored): the Dockerfile installs them from the pinned `assets/fonts/hebrew-fonts.lock.json`
  (URL + SHA-256 per file, `scripts/fetch_hebrew_fonts.py --install`) and `--check`s the FINAL image — a missing, different or unpinned
  file, or an empty lock, FAILS THE BUILD; never edit the lock by hand (`--refresh`). `core/brand_fonts`: `resolve(client_id)` (chain
  per slot + `signature`), a client's own font (fonttools: Hebrew coverage, WOFF→TTF, variable → static weights, rights = a dated log,
  never a gate; files in the client's Drive `brand` folder, record on the brief's row). A font without Hebrew is never the brand font
  without a Hebrew pairing. Renderer: every `render_slide`/`render_set` outside it passes `fonts=`; fallback per RUN, weights are real
  files (bold is never synthesized); the manifest names the font that drew and a brand font that did not draw is a line on the card
  (`render_manifest.font_lines`) — never a silent Rubik. `copy_budget` measures with the client's font and is dropped on a font change.
  The branding page's preview and font samples are pictures from the renderer, never CSS. `tests/test_brand_fonts.py` (CI installs
  fonttools + brotli for it).
- **Branding page "מיתוג" (2026-11-26, docs/BRAND-BRIEF.md §The client's branding page)**: `core/brand_page` is a VIEW of the brand
  brief, never a store — colours = the brief's palette PER audience variant (never flattened), typefaces = a field in its text
  marked [stated]. The TONE is not edited by the client (`core/brand_voice`): shown read-only; the client answers ONE question —
  what may never be said about them (`voice.never_say`, asked once in onboarding, a short line + edit link on the page) — and
  `brand_voice.rule` is appended to EVERY model call made for a client in `claude_json.safe_claude_json_call` (never bypass that
  choke point for client-facing copy; `tests/test_brand_voice.py`); logos = files in the client's `brand` folder listed in `assets.logo_files`. The client's branding is accepted as it
  is; ONE measured friendly note at most, dismissed for good; no branding = the studio leads. Step two (2026-11-27): no sample slide —
  `recent_work` shows the last 4 REAL posts with the colours/fonts their manifests record (none = no card); NO font picker — the SYSTEM
  chooses the brand font from the library (`brand_fonts.direction` / `propose`), the page shows it as real samples with one line of
  why, the client approves (`/typefaces/approve`, no name is ever sent) or asks for something else (`/typefaces/other` → admin
  alert); their own uploaded font (rights confirmed) is the choice; every empty part states what it COSTS (`GAPS`, 5 languages — a new slot needs its line). The card's colour label
  comes from the manifest's `palette` (`render_manifest.palette_view`), and names a variant only when the slide was drawn in it; a render that drew something other than what the slide
  asked for FAILS the card (docs/RENDER-MANIFEST.md §The palette). THE PALETTE IS A RESOURCE, NOT A CAGE (owner, 2026-11-29): brand
  colours are the language of the SITE; a post or an ad in other colours is a normal creative choice — never a failure, a deviation
  or something to approve, and no reason is asked (the 2026-11-27 palette discipline and its deviation card are removed — do not
  bring them back). What stays is the honesty: colours are measured from the pixels and the card reports those. `core/brand_package`: the branding package = three DELIVERABLES (a logo, a branded website,
  two landing pages for different purposes; typography + visual language are what the work establishes, never tiles of their own),
  ONE confirmed MOCKUP per section composed in code from THIS client's material — their logo file, palette variants, product photos
  from the media library, own copy (0 credits, never a model, never a generic template: no product photo = `needs_photos`, nothing
  recorded), "ask Johnny" = a team request,
  every request an admin alert ("buying signal"). `tests/test_brand_page.py`, `tests/test_brand_package.py`. Pose library `agent_poses`: offered before generating,
  last pose never repeated. **No agent ever sets or rebuilds a character** (`set_reference` admin-only,
  `create_element` refuses; `report_element_weak` only). Background removal path NOT in the docs, NOT run
  live. `tests/test_agent_characters.py`.
- **Paid media (2026-11-28, `docs/PAID-MEDIA.md`)**: `core/google_ads_formats` is THE table of Google Ads sizes, ratios,
  character limits and file caps (verified 2026-11-28, re-verify by 2027-02-28; a literal anywhere else fails
  `tests/test_google_ads_formats.py`); judgment in `knowledge/paid-media-craft.md`. Measured on the produced file:
  `core/crop_survival` (the subject survives Google's centre crops) and `core/ad_compress` (to the cap, or
  `CannotReachCap`). The handoff (`core/media_order`): Yoav issues the MEDIA ORDER (he decides the campaign type, never
  the look), text assets are COPY (`core/ad_copy` on `copy_budget.ads_budget` — never the same step as the images),
  Lior produces (`core/paid_media_production`: logos are the client's file, never generated), `hand_over` checks the
  delivery FROM THE FILES (colours are MEASURED by `render_manifest.measure_image` — the one measurement the slide
  renderer shares — and reported, never held against the brand palette) and an
  incomplete set raises `IncompleteDelivery` by name — Yoav is not told — then
  `yoav_verify` re-checks against the platform minimum on its own. Chat: ONE card `prepare_campaign`
  (`core/media_order_actions`, every param optional, **internal accounts only until a live run**, `STOP_FINISH`).
  A video row is a YouTube URL: the order's `youtube_url`, or its `video_file_id` (a media-library video) uploaded
  UNLISTED via `youtube_content_agent.publish` (`purpose: "ad"`). ONE approval (owner, 2026-11-28): the campaign card
  SHOWS the video (`details` → a player on the card) and its approval is the only one — publish skips the Social gate
  ONLY for an ad whose running `prepare_campaign` row names that file (`_ad_card_approves`); nothing is generated for
  a video row. Upload quota: `core/youtube_quota` (tally, `/admin/connections/`, refusal before production, alert at half);
  `upload_video_stream(privacy_status=)` defaults to private and the client card `publish_youtube_from_media` STILL
  uploads Private; the result reports the status YouTube answered; the check asks `youtube_service.public_video_state`
  (reachable, not private). NOTHING is uploaded to Google Ads; uploaded banners are not produced; never run live.
- **Speaking to the client (2026-11-28, `knowledge/client-governance.md` §9)**: a client never reads a platform's
  internal vocabulary. THE table is data in `core/client_speech.py` (`TERMS`: patterns in Latin + transliteration,
  the plain words in 5 languages in TWO forms — `SHORT` = a noun phrase used inside a sentence, long = the explanation,
  used standing alone (`words(key, lang, form)`; an explanation is never put where a noun belongs) — `None` = never
  mentioned) — a new platform = new rows in both, never a prompt line. Agent NAMES (Lior, Maya, Yoav) are the product
  and are said; only internal code names are hidden. "Conversion" is said as the client's ACTUAL action (מכירות /
  פניות, from their confirmed `conversion_types` via `speak_for(client_id)`; "המרות" only when mixed or unknown) and a
  campaign type's short form adds what it does for them (`PURPOSE`). The automatic replacement is a last-resort net
  that is MEASURED, never given grammar: `enforce(agent=)` counts failed / net / blocked per agent
  (api_call_counters `speech_*`), `net_report` → `GET /api/admin/client-speech/net` → `/admin/connections/`. Do not
  build agreement fixing. fr/ar/ru forms are `UNREVIEWED_LANGS` — a native check before the first such client.
- **Google Ads access: NEVER ASSERT IT (owner, 2026-12-01)**: no tier name and no "Google does / does not permit X"
  anywhere — code, comments, docs, prompts. Three such lines went stale and misled two agents. What Google grants is
  not readable through the API; whether a service answers is known only by asking, and the answer is recorded with
  its date (`google_ads_quota.record_planner` / `planner_probe`, on `/admin/connections/`). Our code requires no
  developer token — never make a missing one a reason to refuse or to show "not connected". The daily ceiling is OUR
  guard, ONE constant, `core/google_ads_quota.OPERATIONS_PER_DAY`: counted per operation, shown on
  `/admin/connections/`, refused by name before a call goes out, owner alerted at half. A test fails on a tier claim. A client's real connection
  state: `google_ads_agent.connection_probe` (the button on the same page).
- **The scenario model (2026-12-01)** (`core/scenario_model.py`, `docs/SCENARIO-MODEL.md`): a client with no history gets the
  ARITHMETIC, never a bolder guess. Break-even first (the client's own figures, no benchmark); then THREE scenarios, never one,
  every term with a required `basis.kind` (client | history | market | benchmark | estimate) and its assumption in words. The cost
  per click is `market` — Google Keyword Planner for Israel in Hebrew, read through the client's own account for what it says it
  sells — and a sensitivity table stays ONLY where Google cannot answer (no connected shekel
  account, no phrase, no bid range); "a scenario is not a target" in the text. The ONE external benchmark table is
  `core/ads_benchmarks.py` (US accounts, US dollars — said on every use; only its ratio enters the chain, never a price; re-verify
  by 2027-06-30). No second source, no averaging of publications. Shown on the campaign card, the Google page and — as a
  code-built block `sales_truth` keeps — the proposal. Nothing is assumed in place of the client's order value, margin or budget.
- **The commitment is the quarter, not the campaign (2026-12-01)** (governance §4-§5, `core/campaign_verdict.py`,
  docs/CAMPAIGN-VERDICT.md): we commit to a three-month ACCOUNT target; a campaign is a tool. A campaign that did not prove
  itself is LEARNING (stopped within `LEARNING_MAX_DAYS` and `LEARNING_MAX_SPEND_SHARE` of the monthly budget: what it taught,
  where the budget moves, NO apology) or NEGLIGENCE (past either limit: said plainly, apologised for). The line is in code, the
  words are fixed, an account that is not measuring is never judged. Every scenario output opens with the fixed frame
  (`scenario_model.frame`): a plan, not the commitment, and what it contributes toward the agreed target.
- **Sales from outside the system (2026-12-01)** (`core/reported_sales.py`, `docs/REPORTED-SALES.md`, store `reported_sales:{id}`):
  the client reports a sale in one line (`report_sale` card); the source is asked ONCE, by code, never by the model, and "no" stays
  `unknown`. Three states decided in `clean` from what was given — evidence → `attributed`, a named channel → `self_reported` (who
  said it), nothing → `unknown`; NOTHING is inferred from what was posted or advertised. Business revenue and attributed revenue
  are TWO numbers on separate lines, the customers' word beside and never inside. **A hand-reported sale never counts toward a
  target**: the target modules do not read this store and a test fails if one starts to.
- **The client's Google page** (`core/google_page.py`, `docs/GOOGLE-PAGE.md`, store `google_page:{id}`): five sections,
  all text server-built under §9. Never present one rendering as "the ad" (examples are labelled examples); results
  are PER LANE from the lane recorded at campaign creation, never a blended number and never a guessed lane; a figure
  that was not refreshed carries its date; phrases only for a search campaign (themes are a hint, labelled so). The
  phrases section is INFORMATION ONLY (2026-12-01): the phrases WE chose, Google's estimated cost per click beside each
  (`phrase_prices` → `google_ads_agent.keyword_prices`, remembered `PRICE_DAYS`), why, searches a month and the date
  read — the client chooses nothing there (no field, no selection, a test scans the section); the
  client flags a phrase, Yoav decides; a strategy without a DATED abandon condition is refused and every version is kept.
  Enforced on the OUTPUT: `client_speech.enforce` (named failure → the caller's model rewrite once → the table's
  words → `Blocked`) runs on the chat reply (`_client_chat_answer`, with `allow_from(message)`: a term the client
  used is answered plainly), on every non-admin `agent_actions.card`, and inside `client_agent.log_communication`
  for `outbound` (blocked = nothing stored). A card that quotes object names from the client's own account opts a
  key out with `speech_allow` (the Tag Manager plan cards). An expected result with no stated basis fails the same
  way (`expectation_problems`). `core/campaign_presentation`: where / budget (total + per day) / goal / expected
  result with its basis (history → benchmark → estimate as a range with assumptions) — `prepare_campaign` asks for
  the budget and opens no card without all four. `basis_type` is a REQUIRED FIELD set by the path that produced the
  number, never wording: each type has its fixed sentence (`BASIS_SAYS`; an estimate says "our own estimate … not a
  market figure") and an estimate whose assumptions cite a source is refused. No benchmark data exists in the system. NOT the same file as `core/client_language` (which language a
  client reads). `tests/test_client_speech.py` (`--show` prints a sample presentation).
  app_settings `media_orders:<id>`. `tests/test_media_order.py`, `tests/test_paid_media_checks.py`.
- **Specialist replies (2026-11-22, `core/reply_guards.py`)**: after the model, in
  `support_agent._reply_guards`: a SPECIALIST's off-request content-plan talk and plan card are
  dropped (the manager, persona "general", still orchestrates); a sentence repeated in one reply
  is said once; an offer to connect a channel whose live state is connected is dropped. Sentences
  are removed, never written. Prompt side: the specialist scope rule in
  `PERSONA_SYSTEM_TEMPLATE`, no fixed openers in `PERSONAS[*].voice`, and "I can't" only when true,
  with what CAN be done and what unblocks it (HANDOFF_RULE). `tests/test_specialist_scope.py`.
- **Voice messages (2026-11-15, `docs/VOICE-INPUT.md`)**: `dashboard/assets/voice-input.js` — a
  microphone in each client chat window; the BROWSER's speech recognition turns speech into text
  in the input box, the client reviews/edits and sends ordinary text. **No audio reaches or is
  stored by us**: the script never calls getUserMedia / MediaRecorder / fetch (a test scans for
  them), and there is no server route, key or env var. Not drawn where recognition is missing
  (Firefox) or for staff view. 2-minute cap, Cancel restores the box, calm lines for a refused
  microphone, stops on send / minimise / close / hidden tab. A paid server engine is the owner's
  open decision. The privacy policy must mention it before it is promoted (TODO in
  `docs/SYSTEM-REVIEW.md`; the policy text is frozen until Google answers).
  `tests/test_voice_input.py`.
- **Itzik's approval card (2026-12-06, `renderChange` in `dashboard/assets/itzik-chat.js`)**: (1) the code box has NO
  timer - a card with its box open is `data-engaged` and no refresh, poll or list sync redraws it (the workspace page
  syncs its lists in place with `ItzikChat.syncChanges`, never `textContent = ''`); (2) never quiet - "got it, working"
  is said before the request goes out, then each stage (`afterStep`, `watchChange` polling the read-only
  `/changes/{id}/progress`); (3) the same from every window - all cards of a change are redrawn together from the
  server's state (a card from the chat history is a snapshot), `ERR_WRONG_STATE` redraws instead of failing, and one
  live code per change + step is reused by every window (sessionStorage holds the request id, never the code).
- **Voice conversation, stage 1 = Itzik (2026-12-06, `docs/VOICE.md`, NEVER RUN LIVE)**: ONE BRAIN - the vendor's voice
  agent has no model and no tools; its model is our `/api/voice/llm/v1` (`core/voice_session`), which runs the real
  agent (`operator_agent.ask(voice=True)`) and returns the words spoken, word for word. Identity = the signed address +
  OUR token minted in `voice_session.start` after the admin check (the page names nothing); the vendor's call needs the
  header secret AND the token (`authorize`, fails closed). VOICE APPROVES NOTHING: write is capped to read, no draft
  submit/cancel, no continue. One record: turns are stored by the agent's own entry point (`meta.voice`). One template
  for every vendor agent (`core/voice_agents.config`). **THE GATE IS PER CLIENT (2026-12-06):** all eight agents have a voice;
  `voice_agents.open_for` is the one gate - Itzik = admin session only, the seven client agents ONLY for a client id in the
  admin setting `voice_open_client_ids` (default 27, the owner's test account). Do not open another client until the privacy
  policy covers voice. Client routes `/api/client/voice/{status,start,end,speak}` take the client from the SESSION and the
  agent from the client's record; a spoken turn is the chat's own `_client_chat_turn` under `core/voice_mode`, where
  `agent_actions.decide` refuses, a spoken yes is never the click and a runs-on-ask action stays a card. Read-aloud sends a
  digest of the message, never words. Page: `dashboard/assets/agent-voice.js`, loaded only when status says open. `core/voice_meter`: conversations + the read-aloud button (`/api/admin/operator/speak`,
  message id only, content cache) metered in the `voice` bucket; figures are the vendor's own or "not measured".
  Scripts: `set_elevenlabs_agents_key.sh`, `voice_setup.sh`, `voice_report.sh`. `tests/test_voice.py`.
- **Where a voice call's wait goes + three states + one spend record (2026-12-07, docs/VOICE.md ?Where the wait goes)**:
  MEASUREMENT: `core/voice_trace.breakdown` lays one call out turn by turn (page marks, line, the agent's turn with the chat's own
  stages / model calls / data reads by name via `chat_timing.note_read`, ready, handed over or NEVER spoken); owner script
  `scripts/voice_trace.sh [client] [session]`. Do not optimise the path before a live breakdown exists (the owner's order). The page
  keeps asking `/pending` while it waits (it used to stop at the first `none` - the owed answer was never spoken). A call is always in
  ONE of three drawn states: listening / thinking (seconds counted, alive / quiet / offline) / speaking. `core/spend.py` = THE spend record and THE UNIT: a uallak credit is OUR unit, defined in money. Every `client_costs` row is USD
  first (model tokens at the model's rate; voice = the vendor's amount, else its units x `voice_usd_per_credit`; media on our account
  = units x `media_usd_per_credit`, rows written by `media_gen_service._metered`), then credits at `usd_per_uallak_credit`. A VENDOR'S
  UNITS ARE NEVER SHOWN, NEVER SUMMED, NEVER REACH A CLIENT. No amount and no rate = `no_money_figure` (never zero); unit not set = no
  credit count at all (`unit_set: False`). `spend.admin` (`/api/admin/spend`, `/admin/models/`) and `governance.credits` (the client:
  credits only) share `row_money` / `to_credits` / `kind_of`. Rates: `bash scripts/voice_setup.sh rate|media-rate|credit N`.
  `tests/test_spend.py`.
- **An agent's own action, a ready answer, the shelves page (2026-12-12, client 27)**:
  `support_agent._second_look` - a turn that flagged `capability_gap` (or wrote a wall) with NO proposed action, while
  `available_actions` is not empty, gets ONE standard-tier call that either names a listed action (code proposes it,
  the gap is cleared, the owner hears once) or lets the gap stand. The action list outranks the conversation (prompt
  rule in ACTIONS). Owner's dry run of one turn: `bash scripts/agent_turn_check.sh 27 [persona] [message]`
  (`voice_capabilities.turn_check`). Voice: a turn is timed from INSIDE (`_voice_client_brain` opens `chat_timing`),
  a failed turn records `why_failed`, the holding line starts with the question, and an answer ready after the call
  ended is never left owed: ONE fixed written line (`voice_session.UNSPOKEN`) under it. `core/work_requests._db` is
  `admin_service._db()` - nothing may import `config.secrets` (not in the image). The shelves page: three states never
  drawn alike (loading / designed empty shelf with an "ask Lior" button / ONE failure line with a retry), theme
  variables only. `tests/test_ready_answer_and_own_action.py`.
- **No walls, the media library, ownership (2026-12-07, NEVER RUN LIVE)**: `core/no_wall.py` - "no" only as `refusal`
  `not_in_package` / `credits_used_up` (checked against `governance.credits`), said in fixed words (5 languages); a vague
  "I can't from here" becomes a gap; a gap = Itzik's request (`technical_escalation.report`) + an OWED answer
  (`owed_answers:<client>`), the reply says it is getting sorted (`SORTING`), `technical_escalation._close` -> `no_wall.settled`
  asks the same agent again and posts the answer; still owed after 2 days -> the owner once. `core/search_positions.py` =
  Uri's live page one / moved / just off from Search Console (two cached windows). `core/audio_library.py` = music / voice /
  sound shelves (`audio_library:<client>`); `production_house.music/voice` check it first (`library_id`, `new: true`),
  write every new piece; routes `/api/client/audio-library*`. `production_house.sound` (vendor /v1/sound-generation, <=30 s,
  loop) and `character_voice` (vendor /v1/text-to-voice/design + /v1/text-to-voice, saved once per character, then
  `find_character` = its identity; `voice(character=...)` reads in it). Deletion/departure never removes media:
  `tests/test_departure_keeps_media.py` walks the call graph. A voice call that does not start: the page posts stage +
  code to `/api/client/voice/failed` -> `voice_session.note_failure` (kept in `voice_log_failures`, shown by
  voice_trace.sh, escalated to Itzik); the page's drawing can never end a call.
  `core/media_export.py` + `/api/client/media-export`: every produced file, videos from Drive never through us; the closing
  emails carry the media folder; terms s9_p4. `tests/test_no_wall.py`, `tests/test_audio_library.py`.
- **Work requests between the agents (2026-12-07, `core/work_requests.py`, docs/WORK-REQUESTS.md, NEVER RUN LIVE)**:
  `work_requests.ask(requester, receiver, kind, client_id, params, why)` is the ONE way an agent gets work from another
  agent. A `kind` exists only when the receiver's own module `register`s it (the fence: data crosses, roles do not);
  refusals `outside_domain` / `loop` / `too_deep` (`MAX_DEPTH` 3) / `over_package` (a MEASURED estimate against
  `governance.credits`; no measurement or no package size is recorded as such, never invented). Every request is a row
  in `work_requests:<id>`, admin only (`/admin/team/`, `scripts/work_requests.sh`); nothing in these modules may write
  to a client (a test scans). `core/production_house` = ליאור's kinds (image / video / music / voice / avatar; music
  and narration on uallak's `ELEVENLABS_MEDIA_KEY`, `scripts/set_elevenlabs_media_key.sh`; editing existing footage is
  NOT built). `core/article_media` = אורי asks ליאור for an article's media (client setting `article_media_max`).
  `core/technical_escalation` = a technical problem goes to the operator (queued, worked by the job
  `work-requests-sweep`, reported to the owner AFTER). **Unattended code + deploy is OFF by default**: env
  `OPERATOR_AUTONOMOUS_ENABLED`, read only in the protected `core/operator_changes.py`, turned by the owner
  (`scripts/set_itzik_autonomy.sh`); `operator_changes.stop_reason` (deletes data / keys or secrets / a deploy that
  already failed) stops it whatever the switch says. Do not widen those patterns' exceptions or open the owner-tap
  Tier 2 actions to it without the owner. `tests/test_work_requests.py`. (2026-12-08) The stops match what a change
  DOES (its full edits), and a FOURTH stop: `operator_changes.undeployed` - an automatic deploy never carries
  anything else on master that is not running. He closes what he opened (`close_change`; the card's close button);
  the sweep deletes his `operator/<id>` branches and tracks merged-not-running changes. `tests/test_operator_closing.py`.
- **DEPLOY = `bash scripts/deploy.sh`** (2026-12-08), the owner's command:
  `cd /home/johnosaki94/super-system && git pull && bash scripts/deploy.sh`. Every setting lives in
  `deploy/cloud_run.env`; the workflow runs the same script; nothing else may run `gcloud run deploy` or name a
  deploy flag (`tests/test_deploy_settings.py`). It stamps `BUILD_COMMIT` on every deploy.
- `core/export_service.py` — .xlsx written with stdlib `zipfile` (no openpyxl), a
  print-styled HTML view the browser turns into a PDF (Hebrew needs an embedded font +
  bidi shaping the container lacks), and Google Doc HTML for `drive_service`. Adding an
  exportable dataset means one branch in `api_server._export_dataset`, nothing else.
- `core/tiktok_service.py` — TikTok asks for **`user.info.basic` + `video.upload` only**
  (Upload-to-Inbox = drafts the owner publishes; `video.publish` is Direct Post's scope and is
  NOT requested — `init_direct_post` is unreachable until a content audit). TikTok app review
  approves only scopes the demo shows (rejected 2026-10-29); review text + shot list in
  `docs/TIKTOK-REVIEW.md`. What each grant covers is recorded in `core/tiktok_grant`
  (`tiktok_grant:<id>`, from the callback and every token refresh); a grant without
  `video.upload` or dead → `needs_reconnect` everywhere and the `connect_tiktok` card. The
  client sends a video to their TikTok drafts with the agent_actions card
  `send_tiktok_to_inbox` (client-approved, never Direct Post, no caption). **No size cap of ours
  (owner's policy 2026-11-10, `docs/TIKTOK-UPLOADS.md`):** up to the admin setting
  `tiktok_auto_upload_max_mb` (1536) the client's click is all; above it NO card and no question
  to the client — ONE owner approval (admin bell + email with Approve/Decline), the client reads
  "אני מטפל בזה"; Approve is final. The upload is a DURABLE job (`core/tiktok_uploads`, app_settings
  `tiktok_upload:<id>` + lease `tiktok_upload_lock:<id>`, no migration): 16 MB chunks streamed from
  Drive (`tiktok_service.upload_chunk`, 3 retries each), progress saved per chunk, moved by the
  every-minute scheduler job `tiktok-uploads` (200 s budget per request) and the card's poll —
  never a background task, never --no-cpu-throttling / min instances. Failure after retries = admin
  alert + a calm client line, never the error. Only container/codec block (`core/video_probe`);
  fps/resolution/length are logged and sent anyway. Read-only diagnosis `scripts/tiktok_diagnose.sh`. `video.list`
  (engagement counts) sits behind ONE flag, `ENGAGEMENT_READS_ENABLED` (off): while off,
  `list_videos`/`query_videos` refuse before any HTTP, `tiktok_content_agent.get_engagement_summary`
  answers `engagement_available: False` with no TikTok call, and the Performance card /
  client_state carry note `engagement_counts_not_available_yet` — never `sync_failed`. Turning
  it on needs a Display API review + clients reconnecting. See the tiktok skill.
- **The public landing `/` is reviewed by platforms (Google, TikTok)**: it must stay readable
  without sign-in in English (i18n.js gives English to any browser that asks only for
  languages we don't carry), explain each service literally (Services section — keep it true
  to the code: TikTok is inbox upload, never paid ads or auto-posting), show the pricing
  STRUCTURE (no numbers — those live in `PRICING`), contact `johnny_support@uallak.com`, and
  footer links to `/terms/` and `/privacy/` (Hebrew: `/privacy/he/`) in every language.
  **Homepage v2 (2026-11-15, `docs/HOMEPAGE-V2.md`)**: a presentation layer
  (`dashboard/assets/home-v2.css` + `.js`) behind the admin setting `homepage_v2_enabled`,
  **default OFF**. `dashboard/landing/index.html` carries NO reference to it: the `/` route
  (`core/homepage_v2`) hands the request to the same static handler when off (byte-identical
  page) and adds exactly two tags when on (or for the owner's preview `/?home=v2`). The layer
  may never add, hide or rewrite text or links; the switch is read from memory (background
  refresh) so the public page never waits on the DB. Do not turn it on, and do not edit the
  page's text, until Google has answered the verification. `tests/test_homepage_v2.py`.
- `dashboard/` — static HTML pages served by FastAPI mounts: landing `/`, chat `/chat/`,
  terms `/terms/`, privacy policy `/privacy/` (English, static, no JS — the URL on the Google
  OAuth consent screen; Hebrew twin at `/privacy/he/`; its Google-data sections must stay in step
  with `docs/GOOGLE-SCOPES.md`), login `/login`, client dashboard `/dashboard`, client profile `/profile`
  (picture, external ad-spend transparency report, logout, account closure/transfer),
  admin dashboard `/admin` (ADMIN_PASSWORD login → signed admin_session cookie; separate
  from the X-Admin-Key header that guards server-to-server /api endpoints).
- **Chat timestamps (2026-11-07, `docs/CHAT_TIMESTAMPS.md`)**: stored times are UTC
  (`client_communications.created_at`, `agent_actions.created_at/decided_at/decided_by`); the
  dashboard chat shows them ONLY through `dashboard/assets/chat-time.js` (IANA zones via Intl,
  never a fixed offset): HH:MM per message, day separators היום/אתמול/dd/mm/yyyy, full time on
  hover/long-press, created/decided/who on cards, `[dd/mm/yyyy HH:MM]` in the existing TXT
  download. Zone = `clients.timezone` (default Asia/Jerusalem,
  `migrations/2026-11-07-chat-timezone.sql`) → browser. `tests/test_chat_timestamps.py` (Node).
- **UI translations**: a key missing the reader's language falls back to ENGLISH, then Hebrew
  (`i18n.js t()`). `python scripts/i18n_report.py` reports missing languages and Hebrew that
  bypasses the tables on the client pages; `tests/test_media_tab.py` keeps it at zero (Hebrew
  on purpose = `// i18n-ok` / `data-i18n-skip`).
- `dashboard/assets/` — mounted at `/assets`, shared by every page: `i18n.js` and the
  browser mark (`favicon.svg` + `favicon.png` + `apple-touch-icon.png`, the wordmark's
  lowercase "u" in `#FF4C1F` on `#0D0D0D`). All seven pages carry the same three `<link>`
  tags; the generated `/lp/` client landing pages deliberately do not — those are the
  CLIENT's brand, not ours. `uallak-bg.js` + `uallak-bg.css` = the animated triangle
  background, loaded ONLY by the dashboard, landing, login and sales chat (never admin /
  Control Room): a fixed `z-index:-1`, `pointer-events:none` layer, so nothing on a page may
  give `<html>` a background or it disappears. Tuned values, DPR ≤ 2, stops on a hidden tab,
  12 shards under 640 px, a still frame under reduced motion — `tests/test_background.py`.

## Conventions

- Model: `claude-sonnet-4-6` (default in `core/claude_json.py`) for deliverables; every
  CLIENT-FACING chat turn (concierge, the four personas, the support search answer, interview,
  login moment, feature announcement) uses `CHAT_TURN_MODEL` (`claude-opus-5-5`, low effort,
  `CHAT_TURN_MAX_TOKENS`) so each character sounds like itself; `CLASSIFY_MODEL`
  (`claude-haiku-5-5`) only for steps no client reads (question_filter). The specialists'
  written characters live in `support_agent.PERSONAS[...]["voice"]`, the managers' ONE shared
  voice in `manager_identity.MANAGER_VOICE` — `tests/test_chat_voices.py`.
- Client-facing text in the CLIENT's language (he/en/fr/ar/ru, `core/client_language`, docs/LANGUAGES.md): server lines
  live in 5-language tables, every chat model call gets `reply_language`; `tests/test_language_separation.py` fails on
  Hebrew outside a table in a client-facing module (`core/i18n_gaps`, owner report `/admin/i18n/`). Code, logs, prompts in English.
- **A script reads the admin key ONLY through `scripts/lib/admin_key.sh`** (`load_admin_key`: ADMIN_KEY on the
  service is a Secret Manager reference; a plain value is the fallback; its messages say what was found). Never
  look the key up in a script — `tests/test_admin_key_scripts.py` fails on it.
- Secrets only via env vars, registered in `agents/keys_agent.py` `KEYS` so startup warns
  when one is missing. Never hardcode credentials (a Gmail app password leaked into git
  history once and had to be rotated).
- Prompts must state hard output-length limits — response length is the main latency driver.
  The full proposal pipeline has a < 2-minute target and is not there yet.
- Supabase tables: `clients`, `client_accounts`, `client_agents`, `client_activity`,
  `client_communications`, `client_suggestions`, `leads`, `lead_messages`,
  `client_lead_volume`, `client_leads`, `client_feedback`, `landing_pages`, `login_codes`,
  `alerts`, `client_costs`, `app_settings`, `weekly_reports`. **`leads` is uallak's own acquisition funnel,
  not leads delivered to clients** — a frequent and expensive misreading.
  `client_leads` (core/client_leads.py) is the other direction: people who
  contacted a CLIENT. The two never join.
- Schema changes are hand-applied in the Supabase SQL editor. Put the statements
  in `migrations/<date>-<what>.sql` first so the change is reviewable and
  repeatable — idempotent (`add column if not exists`), and say in the file what
  breaks if it hasn't been run yet.

## Known traps

- PayPal `401 invalid_client` after a deploy: check the PayPal developer dashboard first — a
  stale/deleted Sandbox app on PayPal's side caused this once; it wasn't a code bug.
- Many endpoints are `async def` but call long blocking sync code (LLM calls) — one proposal
  build can block the whole event loop. Prefer plain `def` for blocking endpoints.
- Empathy analysis runs ONCE early (intro only) and is deliberately reused — do not add a
  second full-conversation empathy call; that was removed on purpose for speed.
- **Never re-parent a DOM node from a `mousedown` handler.** `appendChild` on an
  already-attached node is a remove + re-insert, and a subtree that leaves the document
  between mousedown and mouseup gets no `click` event at all. This silently killed every
  button inside the client dashboard's agent chat windows (close / minimize / new chat /
  download / send) — see `focusWindow` in `dashboard/client/index.html`, which now raises a
  window with `z-index` only. Reorder with CSS, not with the DOM.
  **Windows never move on their own (2026-11-25):** the row's flex `order` is written ONLY by
  `applyChatRow` from `CHAT_ROW` — a new window joins the end; click/focus/message/minimise/
  restore never reorder; a manual drag of the header or figure past a neighbour
  (`wireWindowReorder`) is the one way; one click puts the caret in the input
  (`wireWindowClickFocus`); the row + minimised state is kept per client
  (`uallak_cw_row_<id>`) and rebuilt on load (`restoreChatRow`, no focus taken).
  `tests/test_chat_window_order.py`. The
  resize and file-drop handlers follow the same rule (only `--cw-w`/`--cw-h` and classes
  change); `tests/test_chat_uploads.py` fails if a DOM move appears in them.
  Minimise/restore follow it too: a minimised window shows its agent's standing figure
  (`.cw-figure`, built in `buildWindow`) purely via the `.minimized` class — nothing is
  built or moved on that path (`tests/test_team_identity.py`).
- **The concierge's name and face come ONLY from `core/manager_identity`** (ג'וני / ניסים /
  אלינור, the client's choice in `clients.manager_persona`; default: the old female companion
  -> אלינור, else ג'וני). Chat prompt, login greeting, interview, emails, WhatsApp and the
  dashboard (`/api/dashboard` `.manager` / `.manager_options`) all read it; the page keeps
  no copy of the names. Only the name and face differ — never the voice or rules.
  `save_choice` succeeds only when the write is PROVEN (the updated row came back with the value, or a
  fresh read shows it) — an UPDATE matching no row is not an error in PostgREST, and calling it a
  success is what makes a choice "revert" on refresh. Every prompt gets the name via `prompt_line`. Faces:
  `dashboard/assets/agents/<key>-portrait|figure.webp` (+ `.png` fallback, then the initial).
- Language flags are inline SVG in `dashboard/assets/i18n.js` — never emoji (Windows draws
  flag emoji as two letters). The switcher is ONE flag (the current language) that opens the
  other four in a `position:fixed` popover appended to `<body>` (a transformed/filtered header
  would re-anchor it) and clamped inside the viewport; outside click / Escape / Tab-out close it.
- `overflow` / `text-overflow: ellipsis` do **nothing** on an inline element. Several
  header labels are `<span>`s and need an explicit `display: block` to actually clip
  instead of spilling over the controls next to them.
- **2026-12-07, four things (NEVER RUN LIVE; `tests/test_four_things.py`, voice in `tests/test_voice.py`)**:
  (1) **One voice call = one conversation** (docs/VOICE.md §One call): a dropped line is reconnected to the SAME session
  (`voice_session.resume`), the greeting is the page's and only on the first connection (needs `bash scripts/voice_setup.sh`
  after deploy), ending a call never reloads the window, slow work is said aloud and the answer is spoken when ready
  (`pending` + the `READY` nudge), a spoken turn skips the collection window, the gap is the page's stopwatch
  (`scripts/voice_report.sh`). Why the vendor closes the line is NOT known - do not write that it is.
  (2) **An approval nobody completed closes itself and says why** (`core/operator_stale`, docs/OPERATOR.md §Stale
  approvals): codes past their time, proposals, open pull requests (closed on GitHub first), unread deploys. A new
  approval-waiting state must get its expiry there. Owner: `scripts/clear_stale_approvals.sh`.
  (3) **ליאור edits the client's own file** (`core/media_edit`, card `edit_media_file`, docs/MEDIA-EDIT.md): the model
  writes a PLAN, `clean_plan` checks it, the command is built by us - never pass model or client text to a command, and
  never write a size there (social_formats). The bench does not watch or listen; what it cannot do is said (`cannot`),
  never approximated. **An article's media is embedded in the text** (`article_media.embed`).
  (4) **A fault anywhere reaches the operator** (`technical_escalation.fault`, wired at `agent_base.agent_alert`,
  `client_state` and the request middleware) - deduped and capped; do not add a second path.
- **The client's activity tab (2026-12-08, `core/client_timeline.py`)**: the Control Room client view is tabbed
  (overview / activity / organic / paid / social+media / branding / costs; nothing that was on the page was removed - a
  test checks every panel id once). `client_timeline.build(client_id, days, subject)` is ONE read-only timeline from the
  existing records (client_activity, agent_actions, work_requests + Itzik's queue, control-room alerts, the Social
  queue, client_costs) - never a new store. Every activity type has plain Hebrew words in `ACTIVITY` (a test scans the
  code for logged types: a new one needs its words). Approvals, escalations and alerts carry a state and how long they
  took; "needs attention" = open too long, failed, or waiting on the owner. Spend worth noticing = admin setting
  `activity_spend_notice_usd` (default 0.5) or a failed paid call. Route `GET /api/admin/control-room/{id}/timeline`
  (admin only). Each subject tab shows its own history in place. `tests/test_client_timeline.py`.
- **A voice turn never blocks (2026-12-08, docs/VOICE.md §The turn never blocks)**: the vendor ended calls with
  `custom_llm generation failed` (llm_error) while a turn ran work inside it for 6 s. The first words now go out by
  `voice_session.FIRST_WORDS_SECONDS` (2 s): the answer or "I am looking into it", the work continues outside the turn
  and is spoken when ready. Silence turns ("...", the vendor's `user_turn_timeout`) are skipped with the vendor's
  `skip_turn` tool when the request offers it; `turn_timeout` is set (15 s). A call killed by our endpoint is marked
  `failed` on its cost row and counted in `scripts/voice_report.sh`. Read-aloud default model `eleven_v4_turbo`.
  Never put slow work back inside a turn.
- **A real voice turn is never answered with nothing (2026-12-12, docs/VOICE.md §A real turn is never answered with
  nothing)**: the vendor's records of client 27 showed the same greeting ending the call on two days - our first words
  left after its 4 s limit, then an EMPTY answer. A greeting / a thanks is answered at once by a line of ours
  (`voice_session.QUICK`, no agent turn); what the client says while he works gets `ADDED` / `STILL_ON_IT`; `_fixed`
  sends the words BEFORE storing; a call the vendor closed marks nothing (`waiters`, `_publish` keeps the answer on the
  row, the page asks `/pending` on the client's turn too). End of speech is the vendor's turn model, NOT `turn_timeout`
  (15 s = when a silent client is prompted). `voice_agents.config` sends `speculative_turn: false` and
  `cascade_timeout_seconds: 15` (run `scripts/voice_setup.sh` after a deploy that changes it). EVERY call of the vendor
  is logged (`voice_session.answered` / `refused`: `[voice_llm] conv=... status= bytes= empty= first_byte_ms=`), read
  with `scripts/voice_trace.sh 27 [conv_...]` or `scripts/voice_llm_log.sh`. Never add a path that answers a real turn
  with an empty completion, and never store before the words are out.
- **What the team did for you (2026-12-08, `core/team_work.py`)**: the CLIENT's list, NOT the admin timeline. Only
  finished work of the five people the client knows, each line one fixed sentence in 5 languages (`WORK`, gendered
  forms), read through whitelists (`ACTIVITY`, `ACTIONS`, the Social tab's "added", finished work requests between
  teammates). Never faults, approvals, the operator, vendor names (titles pass `vendor_names.scrub`) or money; never a
  claim the record does not prove (a created campaign is "ready to switch on"). `GET /api/client/team-work`; drawn on
  the home page and, per subject, on the organic / paid / social / media / landing pages (`loadTeamDid`). A new kind of
  finished work = one `WORK` entry + its whitelist line. `tests/test_team_work.py`.
- **Four problems of 2026-12-12 (client 27's theme song; `tests/test_four_problems.py`)**:
  (1) MUSIC FROM THE CHAT: `core/music_actions.py` = the client card `create_music` (media + manager), running the same
  `production_house.music` the other agents ask for; library first, the file to the media folder, nothing published,
  one calm refusal + an alert on failure. The vendor call HAS NOT RUN LIVE - the first click is its first call.
  (2) A PROMISE ONLY WITH SOMETHING BEHIND IT: `no_wall.open_gap` returns `opened` only when the operator's request is
  proven open (`_is_open`: `waiting`, or already with him); `no_wall.closing` says `SORTING` on that alone, else
  `NOT_YET` (no promise) and the owner hears at once (`_not_opened`). `chat_fallback.strip_team_routing` returns ""
  when nothing is left - never the promise. A capability_gap ALERT is not work; only the request is.
  (3) THE OPERATOR IS VISIBLE: `core/operator_history.py` (read only) = one time line of requests to him, his queue,
  code changes, actions and reports, each WITH WHOM (owner / agent + name / system); `GET /api/admin/operator/history`,
  the first wide card on `/admin/operator/`. His tools `what_is_connected` (capability -> key NAME + set / not set,
  never a value), `requests_to_me`, `my_history`; SYSTEM: never recommend a vendor, account or payment before
  `what_is_connected` + a code search. Owner: `bash scripts/owed_answers.sh [client]`.
  (4) A STANDING DIRECTION IS THE CLIENT'S, WITH THE MANAGER: a specialist delivers a piece and may only PROPOSE what
  becomes permanent (the brand's sound, look, tone). Prompt rule + field `standing_proposal`; a sentence announcing one
  is removed (`reply_guards.drop_standing_claims`: a standing word AND a brand thing, questions kept);
  `manager_initiative.specialist_reply` records it (kind `direction`) and the manager opens it in fixed words
  ("nothing has been decided"). The specialist's closing line is added only when it was recorded.
- **Repair history with what each fix cost (2026-12-12, `core/repair_history.py`, READ ONLY, `tests/test_repair_history.py`)**:
  ONE ROW PER FAULT from raised to closed (not the operator's time line - that is `operator_history`): who raised it
  (agent + name / system alert / the owner), client, what broke, who handled it, waited until picked up, raised-to-closed,
  the state NOW (`queued` / `waiting` / `change_waits_for_owner` / `shipping` / `nothing_open` = a client's question with
  no request behind it / `fixed_and_deployed` / `answered_no_code_change` / ...), what the fix changed (the code change:
  title, files, PR, who released it) and its COST. Cost = every cost row written while the fault was worked:
  `technical_escalation._work` and `_close` run inside `cost_action("repair" | "repair_answer", ref=request id)`. Bases
  are named and never mixed: `cost_rows` / `operator_run` (a fault from before the labelling: his own `meta.metrics`) /
  `proposing_turn` (a change the owner raised: that one message only) / `not_measured` - NEVER a zero. USD first, credits
  only when `usd_per_uallak_credit` is set (`core/spend`); unmeasured cases are left out of the total and counted beside
  it. Reads of logs / the database / GitHub have no per-call price: listed as the tools he ran, not priced. Two places,
  ONE renderer (`dashboard/assets/repair-history.js`, names no operator - `tests/test_itzik.py` scans assets): the card
  on `/admin/operator/` (`GET /api/admin/operator/repairs`, all clients, filter open / client) and the tab "תיקונים" in
  every client's Control Room view (`GET /api/admin/control-room/{id}/repairs`). Nothing of it enters `client_view` or a
  prompt. A new source of repairs must be labelled with `cost_action(..., ref=request id)` to be priced.
- **What an agent can do in a call (2026-12-12, `core/voice_capabilities.py`)**: a spoken turn carries the written
  chat's own `available_actions`; an agent CAN open any card in a call (it waits in writing), nothing that needs a yes
  runs by voice, in-package research starts by itself, a "simple" turn and a continuation piece carry no actions. The
  spoken NOTE now says so ("YOUR ACTIONS ARE ALL STILL YOURS IN A CALL") - it used to say only what voice cannot do.
  SPOKEN APPROVAL IS NOT BUILT: it is the owner's decision. Owner's read of the running version, no model call:
  `bash scripts/agent_capabilities.sh 27 [action] [all]` (`GET /api/admin/agent-capabilities/{id}`, X-Admin-Key).
- **One name, one function in `agent-voice.js` (2026-12-08)**: a second `function show(...)` silently replaced the
  call's own and the page hung up on every call (docs/VOICE.md §The page hung up). `tests/test_voice_page_calls.py`.
- **How a voice call feels (2026-12-08, docs/VOICE.md §How the call feels)**: the question is the turn (small talk in a call gets `voice_mode.SMALL_TALK_NOTE`, no question back; `voice_session.no_counter_question` removes any "how are you / what can I do" sentence; a greeting-only turn waits `GREETING_BEAT_SECONDS` for the rest); the holding line names the client's question and where he looks (`HOLD_SYSTEM`, `SOURCES`) and writes a `topic` for the screen; readers say real facts while he works through `voice_mode.narrate` (a row in `NARRATION`, only when the question is about it, the reader's own count, owed after the holding line); the page closes the microphone while he speaks (a failed mute is never a drop) and signals the client's turn; thinking shows "X is checking: <question>" + steps from `/pending` `now`; "ok" while he works is folded, a real addition is answered TOGETHER with the question (`carry`). SECOND ROUND (same day): one spoken piece <= `voice_mode.CHUNK_MAX_CHARS` (240); a longer answer = `voice_more` -> `next_piece` written while the previous is spoken (same prompt and data, `remember`; <= `MAX_PIECES`, each through `_clean_piece`); the microphone is open ONLY on the client's turn (closed for the whole answer); a moving bar while he works; `/pending` says working while `working_at` is fresh on ANY instance; greetings carry no question; a thanks in a call is never a yes and never work. `tests/test_voice_feel.py`.
