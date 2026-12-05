import os

KEYS = {
    "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", ""),
    "SUPABASE_URL": os.environ.get("SUPABASE_URL", ""),
    "SUPABASE_SERVICE_KEY": os.environ.get("SUPABASE_SERVICE_KEY", ""),
    "PAYPAL_CLIENT_ID": os.environ.get("PAYPAL_CLIENT_ID", ""),
    "PAYPAL_CLIENT_SECRET": os.environ.get("PAYPAL_CLIENT_SECRET", ""),
    "SESSION_SECRET_KEY": os.environ.get("SESSION_SECRET_KEY", ""),
    "GMAIL_APP_PASSWORD": os.environ.get("GMAIL_APP_PASSWORD", ""),
    "ADMIN_KEY": os.environ.get("ADMIN_KEY", ""),
    # AES-256-GCM master key for per-client credentials (core/secrets_vault):
    # urlsafe base64 of 32 bytes. Missing = connecting any tool fails closed.
    "SECRETS_ENCRYPTION_KEY": os.environ.get("SECRETS_ENCRYPTION_KEY", ""),
    "ADMIN_PASSWORD": os.environ.get("ADMIN_PASSWORD", ""),
    # GOOGLE_ADS_DEVELOPER_TOKEN is deliberately NOT a key here (2026-11-28): our code
    # treats the token as optional, and listing it made its absence a "Missing keys" warning.
    # core/google_ads_service sends it when the env var happens to be set.
    # Google Ads authenticates with the GOOGLE_OAUTH_* pair
    # + the CLIENT's refresh token — there is deliberately no service-account key
    # here. The Google Ads API does not accept service accounts at all (except
    # Workspace domain-wide delegation, which can't reach a client-owned ad
    # account), so a GOOGLE_ADS_SERVICE_ACCOUNT_JSON was never usable and was
    # removed on 2026-08-20. Don't re-add one. NOTE: GOOGLE_SERVICE_ACCOUNT_JSON
    # below (no "ADS") is a DIFFERENT, live credential — Drive, not Ads.
    "GOOGLE_OAUTH_CLIENT_ID": os.environ.get("GOOGLE_OAUTH_CLIENT_ID", ""),
    "GOOGLE_OAUTH_CLIENT_SECRET": os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", ""),
    "META_APP_ID": os.environ.get("META_APP_ID", ""),
    "META_APP_SECRET": os.environ.get("META_APP_SECRET", ""),
    "TIKTOK_CLIENT_KEY": os.environ.get("TIKTOK_CLIENT_KEY", ""),
    "TIKTOK_CLIENT_SECRET": os.environ.get("TIKTOK_CLIENT_SECRET", ""),
    # PUBLIC YouTube search for niche research (core/youtube_service.search_videos,
    # read by core/competitor_research). Plain API key, no OAuth — separate from
    # the GOOGLE_OAUTH_* pair that publishes to a client's own channel. Absent is
    # a SUPPORTED state: niche research falls back to web search alone.
    "YOUTUBE_DATA_API_KEY": os.environ.get("YOUTUBE_DATA_API_KEY", ""),
    # Google Places API (New) — an API KEY, no user consent/OAuth scope
    # (core/places_service, docs/PROSPECTING.md). Project super-system-500410,
    # restricted in the Cloud Console to Places API (New) only; the value lives
    # in Secret Manager and reaches Cloud Run as this env var.
    "GOOGLE_PLACES_API_KEY": os.environ.get("GOOGLE_PLACES_API_KEY", ""),
    # Drive integrations (core/drive_service.py): the service-account JSON key,
    # the offboarded-client archive folder, and the media agent's root folder
    "GOOGLE_SERVICE_ACCOUNT_JSON": os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""),
    "DRIVE_ARCHIVE_FOLDER_ID": os.environ.get("DRIVE_ARCHIVE_FOLDER_ID", ""),
    "DRIVE_MEDIA_FOLDER_ID": os.environ.get("DRIVE_MEDIA_FOLDER_ID", ""),
    # Media generation runs on PER-CLIENT Higgsfield keys (client_accounts,
    # platform='higgsfield') - deliberately no global generation key for CLIENT
    # content. The one exception: uallak's own agents as characters
    # (core/agent_characters) — generated from the reference images the
    # manager set, on uallak's own Higgsfield key (id:secret)
    "HIGGSFIELD_AGENTS_KEY": os.environ.get("HIGGSFIELD_AGENTS_KEY", ""),
    # Voice conversation + read aloud (core/voice_agents): uallak's OWN vendor key, never a client's. Absent is a
    # SUPPORTED state: the voice buttons answer "not set up" and nothing else changes.
    "ELEVENLABS_AGENTS_KEY": os.environ.get("ELEVENLABS_AGENTS_KEY", ""),
    "INSTAWP_API_KEY": os.environ.get("INSTAWP_API_KEY", ""),
    "GREEN_API_INSTANCE_ID": os.environ.get("GREEN_API_INSTANCE_ID", ""),
    "GREEN_API_TOKEN": os.environ.get("GREEN_API_TOKEN", ""),
    # The Application Password baked into the uallak master template site on InstaWP -
    # every provisioned clone inherits it, and provision_site() immediately swaps it
    # for a per-site one (see the website skill)
    "WEBSITE_TEMPLATE_APP_PASSWORD": os.environ.get("WEBSITE_TEMPLATE_APP_PASSWORD", ""),
    # Cloudflare for SaaS — issues certificates for CLIENTS' own landing-page
    # subdomains (core/landing_domains.py). Absent is a SUPPORTED state, not a
    # broken one: landing pages keep serving on the shared app URL and the
    # domain flow reports that the remaining work is on our side.
    "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", ""),
    "CLOUDFLARE_ZONE_ID": os.environ.get("CLOUDFLARE_ZONE_ID", ""),
    # The owner's operator (core/operator_github, docs/OPERATOR.md): a
    # fine-grained token for THIS repo only — Contents, Pull requests, Actions
    # R/W, deliberately WITHOUT Workflows. Secret Manager → env var. Absent is
    # a SUPPORTED state: Tier 1 git reads and all of Tier 3 say "not set up".
    # (Tier 3 also needs OPERATOR_APPROVAL_EMAIL + OPERATOR_CODE_ENABLED —
    # plain settings, not secrets, so they are not listed here.)
    "OPERATOR_GITHUB_TOKEN": os.environ.get("OPERATOR_GITHUB_TOKEN", ""),
    # Open PageRank (core/open_pagerank, docs/SEO-REPORT.md): a FREE key the
    # owner creates, for the public domain-authority number in the organic SEO
    # report's quality score. Absent is a SUPPORTED state: the report scores
    # by editorial judgment only and says so on every row.
    "OPEN_PAGERANK_API_KEY": os.environ.get("OPEN_PAGERANK_API_KEY", ""),
}

def get_key(name):
    key = KEYS.get(name) or os.environ.get(name, "")
    if not key:
        raise ValueError(f"Missing key: {name}")
    return key

def inject_all_keys():
    for name, value in KEYS.items():
        if value:
            os.environ[name] = value

def validate_keys():
    missing = [k for k, v in KEYS.items() if not v]
    if missing:
        print(f"⚠️ Missing keys: {missing}")
        return False
    print("✅ All keys valid")
    return True

inject_all_keys()
