"""uallak's website agent — controls a client's EXISTING WordPress site.

Phase 1 scope (existing sites only): connect via Application Password, read
site state, publish/edit posts and pages, basic SEO fixes (slug, excerpt,
media alt text), install a free SEO plugin. Building NEW sites for clients
without one is Phase 2 — it needs a real hosting/cost decision first (see
.claude/skills/website/SKILL.md, "Phase 2" section).

Like meta_content_agent, this is a pipe, not a brain FOR CONTENT: content
arrives ALREADY GENERATED (title/body/media URLs) and goes to the client's
site. New content defaults to status='draft' — a human reviews and publishes,
same principle as campaigns created PAUSED.

ONE deliberate exception to the old "no LLM calls here at all" rule
(2026-08-01): research_site_landscape() makes LLM calls to turn competitor
research into a build BRIEF. It generates no content and publishes nothing —
the pipe rule's actual purpose (content generation lives in the agent that
owns the content) is intact. Everything else here remains LLM-free.

Connection flow (no OAuth): by default ONE-CLICK — the client approves us on
WordPress's own "Authorize Application" screen (see the "One-click connect"
section); the fallback is the manual form (site URL + WP username +
Application Password → POST /api/website/connect). Both end in
connect_site(), which validates against the live site and stores ONE row in
client_accounts: platform='wordpress', account_id=site URL,
access_token='username:app_password' (WP usernames cannot contain ':').

Costs: everything this agent does is free (core WP REST API + free plugins
from wordpress.org). Anything with a price tag — hosting, domain, paid
plugin/theme licenses — is deliberately NOT reachable from here.

Lead capture: every site this agent BUILDS gets its contact form wired to the
client's own capture endpoint automatically at provision time (see the
"Lead capture" section below) — the client never handles a token or an embed
snippet. That is the only supported install path for a site of ours; the
manual snippet survives only for sites we don't manage.
"""
from core.alert_kinds import broken, business  # noqa: F401
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from supabase import create_client as _supabase_client

from core.parallel import single_flight
from core import wordpress_service as wp
from core.agent_base import agent_alert, log_step, timed_step
from core.claude_json import safe_claude_json_call
from core.secrets_vault import get_client_secret, hydrate

AGENT_NAME = "website_agent"
WORDPRESS_PLATFORM = "wordpress"

VALID_CONTENT_TYPES = ("post", "page")
# draft = default (human reviews before it goes live); publish allowed for
# explicit admin-triggered publishing
VALID_STATUSES = ("draft", "publish")
# Whitelist of fields update_content will pass through to WP — everything else
# in a spec is ignored, so a bad payload can't flip site settings.
EDITABLE_FIELDS = ("title", "content", "excerpt", "slug", "status", "featured_media")

OVERVIEW_CACHE_SECONDS = 300  # same 5-min TTL as the ads agents
RECENT_CONTENT_LIMIT = 5
ISSUE_DEDUP_DAYS = 3  # don't re-alert the same site problem more than ~2x/week

# ── Standing quality rules (every site we build OR edit — not one-time) ──────
# Machine-enforced here: accessibility plugin + accessible/SEO-valid HTML on
# every publish, required page structure, plugin-count budget, alt text, WebP
# (conversion lives in wordpress_service.upload_media_from_url). Template-time
# rules that can't be REST-verified (genuinely mobile-first theme, real RTL
# layout + Hebrew fonts — not a mechanical LTR flip) are enforced as the
# master-template checklist in the website skill. Design decisions come from
# sales-chat data + the client's logo when present — NEVER a design
# questionnaire to the client.

# Required page structure per site: matched loosely against page slug/title
# (English or Hebrew). Home is WP's front page and always exists.
REQUIRED_PAGES = {
    "about":    ("about", "אודות", "מי אנחנו", "עלינו"),
    "services": ("services", "שירותים", "מה אנחנו עושים"),
    "contact":  ("contact", "צור קשר", "יצירת קשר", "צרו קשר"),
    "legal":    ("privacy", "terms", "תקנון", "פרטיות", "מדיניות"),
}
# Loading-speed budget: every plugin adds weight; more than this needs a reason
MAX_ACTIVE_PLUGINS = 8
MEDIA_ALT_SAMPLE = 20

# Neutral-by-industry palettes for clients with no logo yet (hex: primary,
# accent, background). Deliberately conservative and professional — the
# palette is a placeholder a future brand identity replaces, not a design
# statement.
NEUTRAL_PALETTES = {
    "food":     ("#7A3E2E", "#D98E4A", "#FAF6F1"),
    "beauty":   ("#8A5A6B", "#D4A5B5", "#FBF7F8"),
    "kids":     ("#2E6E8A", "#F2B84B", "#F9FBFC"),
    "tourism":  ("#1F6E5C", "#D9A44A", "#F7FAF9"),
    "b2b":      ("#1F3A5F", "#4A7AB5", "#F7F9FB"),
    "home":     ("#4A5A3E", "#A5B58A", "#F9FAF7"),
    "default":  ("#2A3B4C", "#5A8AA8", "#F8F9FA"),
}


def content_quality_issues(html: str, require_excerpt: bool = False,
                           has_excerpt: bool = False) -> list:
    """The shared accessibility + technical-SEO gate for EVERY publish/update.
    Regex heuristics, not a DOM parser — kept deliberately simple; they catch
    the rules' violations in LLM-generated HTML, which is the only HTML that
    flows through here.

    Enforced: no <h1> in the body (WP renders the title as the page's single
    H1), heading hierarchy starts at h2 with no level jumps, alt text on
    every <img>, a label/aria-label on every form field, and (on create) an
    excerpt — core WP's meta-description surface."""
    issues = []
    body = html or ""

    if re.search(r"<h1[\s>]", body, re.I):
        issues.append("body contains an <h1> — the page title is the single H1; start body headings at <h2>")

    levels = [int(m) for m in re.findall(r"<h([1-6])[\s>]", body, re.I)]
    if levels:
        if levels[0] > 2:
            issues.append(f"first heading is <h{levels[0]}> — hierarchy must start at <h2>")
        for previous, current in zip(levels, levels[1:]):
            if current > previous + 1:
                issues.append(f"heading jump <h{previous}> → <h{current}> — nest headings without skipping levels")
                break

    for tag in re.findall(r"<img\b[^>]*>", body, re.I):
        if not re.search(r"""alt\s*=\s*["'][^"']+["']""", tag, re.I):
            issues.append("every <img> needs non-empty alt text (accessibility + SEO standing rule)")
            break

    for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", body, re.I):
        if re.search(r"""type\s*=\s*["'](?:hidden|submit|button)["']""", tag, re.I):
            continue
        labeled = re.search(r"aria-label(?:ledby)?\s*=", tag, re.I)
        id_match = re.search(r"""id\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not labeled and not (id_match and re.search(
                rf"""<label\b[^>]*for\s*=\s*["']{re.escape(id_match.group(1))}["']""", body, re.I)):
            issues.append("every form field needs a <label for=...> or aria-label (accessibility standing rule)")
            break

    if require_excerpt and not has_excerpt:
        issues.append("excerpt is required on new content — it is the page's meta-description surface")
    return issues

_overview_cache = {}  # client_id -> (fetched_at, overview)

# Created lazily — no DB client at import time (api_server imports every agent at startup)
_db_instance = None


def _db():
    global _db_instance
    if _db_instance is None:
        _db_instance = _supabase_client(
            os.environ["SUPABASE_URL"],
            os.environ["SUPABASE_SERVICE_KEY"],
        )
    return _db_instance


def _get_connection(client_id: int) -> dict:
    result = (
        _db().table("client_accounts")
        .select("*")
        .eq("client_id", client_id)
        .eq("platform", WORDPRESS_PLATFORM)
        .eq("status", "active")
        # newest row wins; client_accounts has no created_at column, so order
        # by the auto-incrementing id (same semantics)
        .order("id", desc=True)
        .limit(1)
        .execute()
    )
    # Decrypted right here, for use (core/secrets_vault.get_client_secret)
    return hydrate(result.data[0]) if result.data else {}


def _creds(connection: dict):
    """(site_url, username, app_password) from a client_accounts row."""
    username, _, app_password = (connection.get("access_token") or "").partition(":")
    return connection.get("account_id") or "", username, app_password


def is_connected(client_id: int) -> bool:
    connection = _get_connection(client_id)
    return bool(connection.get("account_id") and ":" in (connection.get("access_token") or ""))


def is_provisioned_by_us(client_id: int) -> bool:
    """True when THIS client's site was created via provision_site (InstaWP,
    billable to us) rather than an existing site they connected — the pull
    point for budget_agent, which needs to know whether the InstaWP hosting
    cost basis (PRICING["website"]["new_site_hosting"]) actually applies."""
    rows = (_db().table("client_activity").select("id")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", "website_provisioned").limit(1).execute().data)
    return bool(rows)


def _log_activity(client_id: int, action_type: str, details: dict, result: dict = None):
    _db().table("client_activity").insert({
        "client_id": client_id,
        "agent_name": AGENT_NAME,
        "action_type": action_type,
        "details": details,
        "result": result or {},
    }).execute()


# ─── Connect ──────────────────────────────────────────────────────────────────

def connect_site(client_id: int, site_url: str, username: str, app_password: str) -> dict:
    """Validate the credentials against the live site, then store the
    connection. Failures return an error dict (bad user input, not an
    incident) — no alert."""
    log_step(AGENT_NAME, "connect_site", f"client {client_id}")
    try:
        site_url = wp.normalize_site_url(site_url)
    except ValueError:
        return {"success": False, "error": "invalid site url"}
    username, app_password = username.strip(), app_password.strip()
    if not username or not app_password:
        return {"success": False, "error": "missing username or application password"}

    try:
        user = wp.get_current_user(site_url, username, app_password)
        info = wp.get_site_info(site_url, username, app_password)
    except wp.WordPressError as e:
        log_step(AGENT_NAME, "connect_site", f"client {client_id}: validation failed — {e}")
        return {"success": False,
                "error": "could not authenticate — check the site URL, username and "
                         "application password (and that the site allows REST API auth)"}
    except Exception as e:
        log_step(AGENT_NAME, "connect_site", f"client {client_id}: site unreachable — {e}")
        return {"success": False, "error": "site unreachable"}

    capabilities = user.get("capabilities") or {}
    from agents.client_agent import upsert_account
    upsert_account(client_id, WORDPRESS_PLATFORM, site_url,
                   f"{username}:{app_password}", "active")
    _overview_cache.pop(client_id, None)
    _log_activity(client_id, "website_connected",
                  {"site_url": site_url, "site_name": info.get("name", ""),
                   "seo_plugin": info.get("seo_plugin"),
                   "can_manage_plugins": bool(capabilities.get("install_plugins"))})
    log_step(AGENT_NAME, "connect_site", f"client {client_id}: connected {site_url}")
    return {"success": True, "site_url": site_url, "site_name": info.get("name", ""),
            "seo_plugin": info.get("seo_plugin"),
            "can_manage_plugins": bool(capabilities.get("install_plugins"))}


# ─── One-click connect (WordPress "Authorize Application", core 5.6+) ────────
#
# The DEFAULT connect path. Only HOW the credential is obtained changes: the
# client approves us on their own wp-admin screen instead of creating and
# pasting an Application Password, and the result goes through connect_site()
# exactly like a pasted one — same validation, same client_accounts row. The
# manual form stays as the fallback (see discover_authorization for when the
# one-click page can't work).
#
# One addition on top of connect_site: CREDENTIAL ROTATION. WordPress hands the
# password back in the success_url QUERY STRING, so it lands in Cloud Run's
# request log, the proxy's log and the browser history. We use it exactly once
# to mint a fresh password over REST (same trick as provision_site), store the
# fresh one, and delete the one that travelled through URLs. If rotation isn't
# possible the original still works and is stored; the activity row says so.

WP_APP_NAME = "uallak"
# Fixed app_id (must be a UUID): every password we hold on a client's site
# carries it, so we can tell ours from the client's own other integrations.
WP_APP_ID = "6f1d3c2a-8b4e-4f7a-9c35-2e7d1a0b5c84"

WP_REJECTED_MESSAGE = (
    'ראיתי שהחיבור לאתר לא אושר — זה בסדר גמור, שום דבר לא השתנה באתר שלכם. 🙂\n\n'
    'אם זה קרה בטעות (או שהחלון נסגר באמצע), אפשר לנסות שוב מתי שנוח: '
    'בכרטיס "האתר שלך" לוחצים "חיבור בלחיצה אחת", ובמסך של וורדפרס לוחצים '
    'על כפתור האישור (באנגלית: "Yes, I approve of this connection").\n\n'
    'מה בדיוק אנחנו מקבלים? גישה לפרסם ולערוך תכנים באתר בשמכם. אפשר לבטל אותה '
    'בכל רגע מתוך ניהול האתר (משתמשים ← פרופיל ← Application Passwords), '
    'והסיסמה הרגילה שלכם לא נחשפת אלינו אף פעם.\n\n'
    'יש התלבטות? כתבו לי כאן ואסביר.')


def start_authorize_connect(client_id: int, site_url: str, return_urls) -> dict:
    """Build the wp-admin "Authorize Application" URL for this client's site.

    `return_urls(resolved_site_url) -> (success_url, reject_url)` is supplied
    by the API layer (which owns the signed state + nonce cookie); it is called
    with the site as RESOLVED here, so the state pins the URL we will actually
    store. WordPress returns reject_url untouched, so the state must be inside
    both URLs.

    Returns {"success": True, "authorize_url", "site_url", "discovered"} or
    {"success": False, "code": ERR_X}."""
    from urllib.parse import urlencode

    try:
        site_url = wp.normalize_site_url(site_url)
    except ValueError:
        return {"success": False, "code": "ERR_SITE_URL_REQUIRED"}
    if is_connected(client_id):
        return {"success": False, "code": "ERR_WEBSITE_ALREADY_CONNECTED"}

    found = wp.discover_authorization(site_url)
    base = found.get("rest_base") or site_url
    log_step(AGENT_NAME, "start_authorize_connect",
             f"client {client_id}: {base} reachable={found['reachable']} "
             f"wp={found['is_wordpress']} available={found['available']}")
    if not found["reachable"]:
        return {"success": False, "code": "ERR_SITE_UNREACHABLE"}
    if base.startswith("http://"):
        # Core turns application passwords off without HTTPS — neither path works
        return {"success": False, "code": "ERR_SITE_NOT_HTTPS"}
    if found["available"] is False:
        # WordPress, but the feature is switched off (security plugin / host).
        # The manual form needs the same feature, so we say so instead of
        # pretending the fallback will help.
        return {"success": False, "code": "ERR_WP_APP_PASSWORDS_DISABLED"}
    if found["available"] is None and wp.detect_wordpress(base)["confidence"] == "unlikely":
        # REST index unreadable AND the homepage shows no WordPress tells —
        # don't send them to a wp-admin URL that would just 404
        return {"success": False, "code": "ERR_NOT_WORDPRESS"}

    endpoint = found["authorize_url"] or f"{base}/wp-admin/authorize-application.php"
    success_url, reject_url = return_urls(base)
    query = urlencode({"app_name": WP_APP_NAME, "app_id": WP_APP_ID,
                       "success_url": success_url, "reject_url": reject_url})
    joiner = "&" if "?" in endpoint else "?"
    _log_activity(client_id, "website_authorize_started",
                  {"site_url": base, "discovered": found["available"] is True})
    return {"success": True, "authorize_url": f"{endpoint}{joiner}{query}",
            "site_url": base, "discovered": found["available"] is True}


def _mint_password(site_url: str, username: str, password: str) -> tuple:
    """Mint a fresh Application Password of ours (WP_APP_ID), authenticating
    with `password`. (new_password, new_uuid), or ("", "") when the site
    refused. Never logs either password."""
    try:
        created = wp.rest_post(site_url, "wp/v2/users/me/application-passwords",
                               username, password,
                               data={"name": WP_APP_NAME, "app_id": WP_APP_ID})
    except Exception as e:
        log_step(AGENT_NAME, "rotate_password", f"{site_url}: mint failed — {e}")
        return "", ""
    return created.get("password") or "", created.get("uuid") or ""


def _revoke_password(site_url: str, username: str, old_password: str,
                     new_password: str, new_uuid: str) -> bool:
    """Delete exactly the password `old_password` is (found by introspecting
    it), authenticated with the new one. True when it is gone."""
    try:
        old_uuid = (wp.introspect_application_password(site_url, username, old_password)
                    .get("uuid") or "")
        if old_uuid and old_uuid != new_uuid:
            wp.delete_application_password(site_url, username, new_password, old_uuid)
            return True
    except Exception as e:
        # The new one works; the old one lingering is the pre-rotation state,
        # not a broken connection. Logged, not alerted.
        log_step(AGENT_NAME, "rotate_password", f"{site_url}: could not delete the original — {e}")
    return False


def _rotate_authorized_password(site_url: str, username: str, password: str) -> str:
    """Mint a replacement for the URL-borne password and delete the original.
    Returns the new password, or "" when rotation wasn't possible (the caller
    then stores the original). Never deletes anything but the one password
    WordPress just issued to us."""
    new_password, new_uuid = _mint_password(site_url, username, password)
    if not new_password:
        return ""
    _revoke_password(site_url, username, password, new_password, new_uuid)
    return new_password


def rotate_stored_password(client_id: int) -> dict:
    """Replace the Application Password we STORE for this client's site (the
    PHP2Shell response — core/php_exposure; reached only through the
    admin-approved agent_actions 'rotate_wordpress_password').

    Same mint/delete primitives as one-click connect, in the order that can
    never strand the connection: mint → prove the new one works → store it
    (encrypted, client_agent.upsert_account) → only then delete the old one.
    If any step before the store fails, the stored password is unchanged.
    Neither password is ever logged or returned."""
    site_url, username, old_password = _creds(_get_connection(client_id))
    if not site_url or not username or not old_password:
        return {"success": False, "errors": ["no connected WordPress site with a stored password"]}
    log_step(AGENT_NAME, "rotate_stored_password", f"client {client_id}: {site_url}")
    new_password, new_uuid = _mint_password(site_url, username, old_password)
    if not new_password:
        return {"success": False, "errors": [
            "the site did not issue a new Application Password (stored one rejected, REST API "
            "blocked, or application passwords switched off) — the stored password is unchanged"]}
    try:
        wp.get_current_user(site_url, username, new_password)
    except Exception as e:
        try:   # don't leave an unusable password of ours on their site
            if new_uuid:
                wp.delete_application_password(site_url, username, old_password, new_uuid)
        except Exception:
            pass
        return {"success": False, "errors": [f"the new password did not work ({type(e).__name__}) "
                                              "— the stored password is unchanged"]}
    from agents.client_agent import upsert_account
    upsert_account(client_id, WORDPRESS_PLATFORM, site_url, f"{username}:{new_password}", "active")
    _overview_cache.pop(client_id, None)
    old_revoked = _revoke_password(site_url, username, old_password, new_password, new_uuid)
    log_step(AGENT_NAME, "rotate_stored_password",
             f"client {client_id}: {site_url} new password stored, old revoked={old_revoked}")
    return {"success": True, "site_url": site_url, "old_revoked": old_revoked}


def complete_authorize_connect(client_id: int, site_url: str, user_login: str,
                               password: str) -> dict:
    """WordPress approved: rotate the credential, then store it through
    connect_site() — the same validation and storage as the manual form.

    site_url comes from OUR signed state, never from the callback's query
    string (that one is WP's site_url(), which can differ from where the REST
    API lives, and is attacker-controllable in a forged link)."""
    user_login, password = (user_login or "").strip(), (password or "").strip()
    if not user_login or not password:
        return {"success": False, "error": "missing credentials from WordPress"}
    rotated = _rotate_authorized_password(site_url, user_login, password)
    result = connect_site(client_id, site_url, user_login, rotated or password)
    if not result.get("success") and rotated:
        # Rotation proved the credential works, so this is unusual — don't
        # leave an orphaned password of ours behind on their site
        try:
            uuid = (wp.introspect_application_password(site_url, user_login, rotated)
                    .get("uuid") or "")
            if uuid:
                wp.delete_application_password(site_url, user_login, rotated, uuid)
        except Exception:
            pass
    _log_activity(client_id, "website_authorize_completed",
                  {"site_url": site_url, "connected": bool(result.get("success")),
                   "credential_rotated": bool(rotated)})
    return result


def record_authorize_rejected(client_id: int, site_url: str) -> None:
    """The client clicked "No" (or the approval page bounced them back). Not a
    dead end: אורי explains in his thread what happened and how to retry, in
    fixed wording — the dashboard opens that thread and the retry button."""
    from agents.client_agent import log_communication
    _log_activity(client_id, "website_authorize_rejected", {"site_url": site_url})
    log_communication(client_id, "outbound", _website_channel(), WP_REJECTED_MESSAGE)


# ─── Existing site: detect, then TWO distinct paths ───────────────────────────
#
# A client who already has a website gets one of two genuinely different offers,
# and the difference is the whole point of this section:
#
#   WordPress  -> MIGRATION. Their content, design and media come across.
#   Not WP     -> REBUILD. A new site informed by the old one. NOT a transfer.
#
# Detection is automatic (wp.detect_wordpress) so the client never has to know
# what their site is built with. Uncertainty routes to REBUILD on purpose: a
# wrong "yes" promises a migration that cannot happen, a wrong "no" only offers
# a rebuild they can decline.
#
# ## Why migration is a HUMAN runbook and not an API call (investigated 2026-08-04)
#
# InstaWP's own migration (InstaMigrate) is dashboard-driven: you enter the
# source URL, are REDIRECTED to log in with WordPress admin credentials on that
# site, and approve the connection interactively. There is no documented
# endpoint that takes a URL and migrates it, and that authorization step cannot
# be performed by our backend.
#
# The InstaMigrate PLUGIN does expose REST primitives (/db/export, /db/import
# with source_url, /files/archive, /files/download, /files/extract,
# /files/search-replace, /disk-probe), authenticated by Application Password —
# the exact credential our connect flow already collects. So a fully automated
# migration is *technically* reachable. It is deliberately NOT built:
#   - it requires installing a plugin whose own docs say to delete it right
#     after use, on the client's LIVE business site;
#   - the destination is permanently overwritten, with no undo;
#   - it is a multi-step, large-payload sequence with no transactional safety,
#     and nothing here can be tested before it runs on real data.
# Same house rule as PAUSED campaigns, draft posts and Drive-review media: a
# human makes the irreversible tap. What we automate is everything up to it.

ASSESSMENT_ACTIVITY = "website_existing_assessed"
PATH_MIGRATE = "migrate"
PATH_REBUILD = "rebuild"

# Only these confidences are allowed to offer a migration — see the module note
# above on why uncertainty must route to rebuild.
_MIGRATE_CONFIDENCE = ("certain", "likely")


def _website_channel() -> str:
    """אורי's own chat thread. Expectation-setting about the client's site is
    his subject, and personas keep separate conversations by channel."""
    from agents.support_agent import persona_channel
    return persona_channel("website")


def assess_existing_site(client_id: int, site_url: str) -> dict:
    """Detect what the client's existing site is, record it, and explain the
    resulting path IN CHAT. Returns the assessment plus the offered path.

    The explanation is fixed Hebrew text rather than an LLM paraphrase on
    purpose: it is a PROMISE about what the client will and will not get, and
    that wording must never drift between runs. The assessment is also fed to
    the website persona's reads, so אורי can answer follow-ups about it live —
    fixed promise, conversational follow-up."""
    from agents.client_agent import log_communication

    log_step(AGENT_NAME, "assess_existing_site", f"client {client_id}: {site_url[:80]}")
    detection = wp.detect_wordpress(site_url)
    path = (PATH_MIGRATE
            if detection["is_wordpress"] and detection["confidence"] in _MIGRATE_CONFIDENCE
            else PATH_REBUILD)

    _log_activity(client_id, ASSESSMENT_ACTIVITY, {
        "site_url": detection.get("site_url", site_url),
        "is_wordpress": detection["is_wordpress"],
        "confidence": detection["confidence"],
        "signals": detection["signals"],
        "reachable": detection["reachable"],
        "offered_path": path,
    })

    if path == PATH_MIGRATE:
        hedge = ("" if detection["confidence"] == "certain" else
                 "\nנאמת את זה סופית מול האתר לפני שמתחילים — אם יתברר אחרת, נעדכן אתכם מיד. ")
        message = (
            f'בדקנו את {detection.get("site_url", site_url)} — זה אתר וורדפרס. ✅{hedge}\n\n'
            'זה אומר שאפשר לעשות העברה אמיתית: התוכן, העיצוב, התמונות והעמודים '
            'שלכם עוברים כמו שהם לשרת שלנו. לא בונים מחדש — מעבירים.\n\n'
            'מה שחשוב שתדעו מראש:\n'
            '• זה לא מיידי. העברה נעשית בליווי אנושי שלנו ולוקחת בדרך כלל '
            'יום עד שלושה ימי עבודה.\n'
            '• נצטרך גישת מנהל לאתר הקיים — נסביר בדיוק איך, בלי שתצטרכו להתעסק בטכני.\n'
            '• האתר הקיים שלכם ממשיך לעבוד כרגיל לאורך כל התהליך. לא נוגעים בו '
            'עד שהעותק החדש מוכן ואתם מאשרים.\n\n'
            'רוצים שנתחיל? לחצו על "בקשת העברה" בכרטיס האתר — ואני כאן לכל שאלה.')
    elif not detection["reachable"]:
        message = (
            f'ניסינו לבדוק את {site_url} ולא הצלחנו להגיע אליו מהשרת שלנו. '
            'זה קורה — לפעמים זו חומת אש, כתובת עם טעות קטנה, או אתר שחוסם בדיקות '
            'אוטומטיות.\n\n'
            'כדי לא להבטיח לכם משהו שלא בדקנו: בלי לראות את האתר איננו יכולים '
            'להתחייב שהעברה אפשרית. שתי אפשרויות — תבדקו שהכתובת מדויקת ונריץ שוב, '
            'או שנתחיל אתר חדש שבנוי בהשראת הקיים. כתבו לי כאן ונחליט יחד.')
    else:
        message = (
            f'בדקנו את {detection.get("site_url", site_url)} — הוא לא בנוי על וורדפרס.\n\n'
            'אני רוצה להיות מדויק אתכם: במקרה כזה אי אפשר "להעביר" את האתר. '
            'מה שכן אפשר — ואנחנו עושים את זה טוב — זה לבנות אתר וורדפרס חדש '
            'שמבוסס על הקיים: נעבור על המבנה, על התכנים ועל המסרים שלכם, ניקח מהם '
            'את מה שעובד ונבנה מזה אתר חדש ומהיר.\n\n'
            'מה שחשוב שתדעו מראש:\n'
            '• זו בנייה מחדש, לא העתקה. העיצוב יהיה חדש — לא זהה לקיים.\n'
            '• תוכן ותמונות שתרצו לשמר — נעביר ידנית את מה שרלוונטי, לא הכל אוטומטית.\n'
            '• האתר הקיים שלכם נשאר באוויר עד שתחליטו אחרת. אנחנו לא נוגעים בו.\n\n'
            'אם זה נשמע נכון, לחצו על "בנו לי אתר חדש" בכרטיס האתר. יש שאלות? כתבו לי כאן.')

    log_communication(client_id, "outbound", _website_channel(), message)
    return {"success": True, "path": path, "detection": detection, "message": message}


def latest_assessment(client_id: int) -> dict:
    """The newest existing-site assessment, for the dashboard card and for
    אורי's persona reads. {} when the client never ran one."""
    rows = (_db().table("client_activity").select("details,created_at")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", ASSESSMENT_ACTIVITY)
            .order("created_at", desc=True).limit(1).execute().data or [])
    if not rows:
        return {}
    return {**(rows[0].get("details") or {}), "assessed_at": rows[0].get("created_at", "")}


def request_migration(client_id: int) -> dict:
    """Client asks to migrate their existing WordPress site to us.

    Records the request, tells the client honestly what happens next, and
    ALERTS Johnny with the runbook. This does NOT perform a migration — see the
    section note above for why InstaWP's own flow needs an interactive human
    authorization that our backend cannot provide. Everything up to the
    irreversible step is automated; the step itself is Johnny's."""
    from agents.client_agent import log_communication

    assessment = latest_assessment(client_id)
    if not assessment:
        return {"success": False, "code": "ERR_NO_ASSESSMENT",
                "errors": ["no existing-site assessment on file — run assess first"]}
    if assessment.get("offered_path") != PATH_MIGRATE:
        # Refusing beats quietly starting the wrong process: the client was told
        # a rebuild is the honest option, and this endpoint must not contradict it.
        return {"success": False, "code": "ERR_NOT_MIGRATABLE",
                "errors": ["the assessed site is not WordPress — the offered path is a rebuild"]}
    if is_connected(client_id):
        return {"success": False, "code": "ERR_WEBSITE_ALREADY_CONNECTED",
                "errors": ["client already has a connected website"]}

    site_url = assessment.get("site_url", "")
    _log_activity(client_id, "website_migration_requested",
                  {"site_url": site_url, "confidence": assessment.get("confidence", "")})
    log_communication(client_id, "outbound", _website_channel(),
                      'קיבלנו את הבקשה להעברת האתר. 🚚\n'
                      'הצוות שלנו מתחיל בתהליך ויחזור אליכם עם השלב הבא — בדרך כלל '
                      'תוך יום עסקים. בינתיים אין שום דבר שצריך לעשות, והאתר הקיים '
                      'שלכם ממשיך לעבוד כרגיל.')
    agent_alert(AGENT_NAME, [
        business(f"client {client_id} requested a WordPress MIGRATION of {site_url} "
        f"(detection confidence: {assessment.get('confidence')}). "
        f"MANUAL RUNBOOK — this is not automated: (1) provision the destination site "
        f"via POST /api/website/provision if one doesn't exist yet; (2) in the InstaWP "
        f"dashboard run InstaMigrate, entering {site_url} as source and authorising with "
        f"the client's WP admin login, then the destination site and authorise; "
        f"(3) confirm the migrated copy with the client BEFORE any DNS change. "
        f"Note the destination is permanently overwritten. See .claude/skills/website/SKILL.md.")])
    return {"success": True, "status": "requested", "site_url": site_url}


def start_rebuild_from_existing(client_id: int, background_tasks=None) -> dict:
    """Non-WordPress path: build a NEW site informed by the existing one.

    Deliberately routes through `request_self_provision` rather than calling
    `provision_site` directly — that is where the entitlement check, the
    duplicate guard and the billable-trigger audit live, and a second door into
    a money-spending call is exactly the kind of thing that drifts. All this
    adds is recording the existing site as REFERENCE material first, so the
    build brief can use it."""
    assessment = latest_assessment(client_id)
    if assessment.get("site_url"):
        try:
            reference = wp.public_page_summary(assessment["site_url"])
            _log_activity(client_id, "website_rebuild_reference",
                          {"site_url": assessment["site_url"], "reference": reference})
        except Exception as e:
            # Reference material is enrichment; a rebuild proceeds without it
            log_step(AGENT_NAME, "start_rebuild_from_existing",
                     f"client {client_id}: reference capture failed: {e}")
    return request_self_provision(client_id, background_tasks=background_tasks)


def _rebuild_reference(client_id: int) -> dict:
    """The captured reference material, for the build brief. {} when the client
    came in through the plain "I have no site" door — which is the normal case."""
    rows = (_db().table("client_activity").select("details")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", "website_rebuild_reference")
            .order("created_at", desc=True).limit(1).execute().data or [])
    if not rows:
        return {}
    details = rows[0].get("details") or {}
    reference = details.get("reference") or {}
    if not reference.get("available"):
        return {}
    return {"existing_site_url": details.get("site_url", ""),
            "title": reference.get("title", ""),
            "description": reference.get("description", ""),
            "headings": reference.get("headings", [])}


# ─── Overview (support chat + admin) ──────────────────────────────────────────

@single_flight   # one live read per client at a time (core/parallel; the chat reads in parallel)
def get_site_overview(client_id: int) -> dict:
    """Site name, SEO plugin, recent posts/pages. Cached 5 minutes so the
    support chat can always include it, same as campaign performance."""
    cached = _overview_cache.get(client_id)
    if cached and time.time() - cached[0] < OVERVIEW_CACHE_SECONDS:
        return cached[1]

    connection = _get_connection(client_id)
    if not connection:
        return {"connected": False}
    site_url, username, app_password = _creds(connection)

    overview = {"connected": True, "site_url": site_url}
    try:
        info = wp.get_site_info(site_url, username, app_password)
        overview["site_name"] = info.get("name", "")
        overview["seo_plugin"] = info.get("seo_plugin")
        for content_type, field in (("post", "recent_posts"), ("page", "pages")):
            items = wp.list_content(site_url, username, app_password,
                                    content_type, limit=RECENT_CONTENT_LIMIT)
            overview[field] = [
                {"id": item["id"],
                 "title": (item.get("title") or {}).get("rendered", ""),
                 "status": item.get("status"), "modified": item.get("modified")}
                for item in items
            ]
    except Exception as e:
        # Same contract as the ads agents' getters. support_agent drops an
        # errored read before the model sees it and treats it as a same-turn
        # failure. Not alerted here: run_health_scan covers a broken site daily.
        overview["error"] = str(e)

    _overview_cache[client_id] = (time.time(), overview)
    return overview


# ─── Content (publish / edit) ─────────────────────────────────────────────────

def _validate_publish_spec(spec: dict) -> list:
    errors = []
    if spec.get("kind", "post") not in VALID_CONTENT_TYPES:
        errors.append(f"kind must be one of {VALID_CONTENT_TYPES}")
    if not (spec.get("title") or "").strip():
        errors.append("title is required")
    if not (spec.get("content") or "").strip():
        errors.append("content is required")
    if spec.get("status", "draft") not in VALID_STATUSES:
        errors.append(f"status must be one of {VALID_STATUSES}")
    # Standing quality rules apply to every piece of content we create
    errors.extend(content_quality_issues(spec.get("content", ""),
                                         require_excerpt=True,
                                         has_excerpt=bool((spec.get("excerpt") or "").strip())))
    return errors


def publish_content(client_id: int, spec: dict, alert: bool = True) -> dict:
    """Create a post or page from already-generated content. Defaults to
    draft — an explicit status='publish' is the human sign-off. alert=False:
    the caller raises its own (deduped) alert — the client-chat draft path."""
    errors = _validate_publish_spec(spec)
    if errors:
        return {"success": False, "errors": errors}
    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "errors": ["website not connected"]}
    site_url, username, app_password = _creds(connection)

    kind = spec.get("kind", "post")
    fields = {"title": spec["title"], "content": spec["content"],
              "status": spec.get("status", "draft")}
    for optional in ("excerpt", "slug"):
        if spec.get(optional):
            fields[optional] = spec[optional]

    try:
        created = timed_step(
            AGENT_NAME, "publish_content",
            lambda: wp.create_content(site_url, username, app_password, kind, fields))
    except wp.WordPressError as e:
        if alert:
            agent_alert(AGENT_NAME, [f"client {client_id}: publish to {site_url} failed: {e}"])
        return {"success": False, "errors": [str(e)]}

    _overview_cache.pop(client_id, None)
    result = {"success": True, "id": created.get("id"), "kind": kind,
              "status": created.get("status"), "link": created.get("link", "")}
    _log_activity(client_id, "website_content_created",
                  {"kind": kind, "title": spec["title"], "status": fields["status"]},
                  {"id": created.get("id"), "link": created.get("link", "")})
    log_step(AGENT_NAME, "publish_content",
             f"client {client_id}: {kind} {created.get('id')} ({fields['status']})")
    return result


def draft_edit_url(client_id: int, post_id) -> str:
    """wp-admin edit screen for a post we created. A DRAFT's public `link` is
    a ?p= URL that 404s for anyone not logged in; the edit screen is where the
    client actually reviews and presses Publish. "" when unknown."""
    site_url = _get_connection(client_id).get("account_id") or ""
    if not site_url or not post_id:
        return ""
    return f"{site_url.rstrip('/')}/wp-admin/post.php?post={int(post_id)}&action=edit"


def update_content(client_id: int, content_type: str, content_id: int, fields: dict) -> dict:
    """Edit an existing post/page. Only EDITABLE_FIELDS pass through."""
    if content_type not in VALID_CONTENT_TYPES:
        return {"success": False, "errors": [f"content_type must be one of {VALID_CONTENT_TYPES}"]}
    allowed = {k: v for k, v in (fields or {}).items() if k in EDITABLE_FIELDS}
    if not allowed:
        return {"success": False, "errors": [f"no editable fields given (allowed: {EDITABLE_FIELDS})"]}
    if "status" in allowed and allowed["status"] not in VALID_STATUSES:
        return {"success": False, "errors": [f"status must be one of {VALID_STATUSES}"]}
    if "content" in allowed:
        # Edits must meet the same standing quality rules as new content
        quality = content_quality_issues(allowed["content"])
        if quality:
            return {"success": False, "errors": quality}
    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "errors": ["website not connected"]}
    site_url, username, app_password = _creds(connection)

    try:
        updated = timed_step(
            AGENT_NAME, "update_content",
            lambda: wp.update_content(site_url, username, app_password,
                                      content_type, content_id, allowed))
    except wp.WordPressError as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: update {content_type} "
                                 f"{content_id} on {site_url} failed: {e}"])
        return {"success": False, "errors": [str(e)]}

    _overview_cache.pop(client_id, None)
    _log_activity(client_id, "website_content_updated",
                  {"content_type": content_type, "content_id": content_id,
                   "fields": sorted(allowed)},
                  {"link": updated.get("link", "")})
    return {"success": True, "id": updated.get("id"),
            "status": updated.get("status"), "link": updated.get("link", "")}


def update_alt_text(client_id: int, media_id: int, alt_text: str) -> dict:
    """The classic quick SEO fix — alt text is a core WP media field."""
    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "errors": ["website not connected"]}
    site_url, username, app_password = _creds(connection)
    try:
        wp.update_media(site_url, username, app_password, media_id,
                        {"alt_text": alt_text})
    except wp.WordPressError as e:
        return {"success": False, "errors": [str(e)]}
    _log_activity(client_id, "website_seo_updated",
                  {"media_id": media_id, "field": "alt_text"})
    return {"success": True, "media_id": media_id}


# ─── SEO plugin install ───────────────────────────────────────────────────────

def install_seo_plugin(client_id: int, slug: str = wp.DEFAULT_SEO_PLUGIN_SLUG) -> dict:
    """Install + activate a FREE SEO plugin from wordpress.org (default:
    Yoast). No-op if one is already active. Needs the WP user to have the
    install_plugins capability (admins do)."""
    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "errors": ["website not connected"]}
    site_url, username, app_password = _creds(connection)

    try:
        info = wp.get_site_info(site_url, username, app_password)
        if info.get("seo_plugin"):
            return {"success": True, "already_installed": info["seo_plugin"]}
        installed = timed_step(
            AGENT_NAME, "install_seo_plugin",
            lambda: wp.install_plugin(site_url, username, app_password, slug))
    except wp.WordPressError as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: SEO plugin install on "
                                 f"{site_url} failed: {e}"])
        return {"success": False, "errors": [str(e)]}

    _overview_cache.pop(client_id, None)
    _log_activity(client_id, "website_seo_plugin_installed",
                  {"slug": slug}, {"plugin": installed.get("plugin", "")})
    log_step(AGENT_NAME, "install_seo_plugin", f"client {client_id}: {slug} installed")
    return {"success": True, "plugin": installed.get("plugin", ""),
            "status": installed.get("status", "")}


# ─── Standing quality rules: site-level checks + brand identity ──────────────

def install_accessibility_plugin(client_id: int) -> dict:
    """Israeli-standard-5568 accessibility plugin on every site — same
    auto-install pattern as the SEO plugin. Tries the free candidates in
    order (a slug occasionally disappears from wordpress.org; the second is
    the fallback, not a choice the client makes)."""
    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "errors": ["website not connected"]}
    site_url, username, app_password = _creds(connection)

    try:
        installed = {p.get("plugin", "") for p in wp.list_plugins(site_url, username, app_password)}
        for slug in wp.ACCESSIBILITY_PLUGIN_SLUGS:
            if any(slug in plugin for plugin in installed):
                return {"success": True, "already_installed": slug}
    except wp.WordPressError as e:
        return {"success": False, "errors": [f"could not list plugins: {e}"]}

    errors = []
    for slug in wp.ACCESSIBILITY_PLUGIN_SLUGS:
        try:
            result = timed_step(
                AGENT_NAME, "install_accessibility_plugin",
                lambda s=slug: wp.install_plugin(site_url, username, app_password, s))
            _log_activity(client_id, "website_accessibility_plugin_installed",
                          {"slug": slug}, {"plugin": result.get("plugin", "")})
            return {"success": True, "plugin": result.get("plugin", "")}
        except wp.WordPressError as e:
            errors.append(f"{slug}: {e}")
    agent_alert(AGENT_NAME, [f"client {client_id}: accessibility plugin install failed "
                             f"on {site_url}: {'; '.join(errors)}"])
    return {"success": False, "errors": errors}


def run_standards_check(client_id: int, auto_install_plugins: bool = True) -> dict:
    """The standing site-level checklist, run after provisioning and on
    demand: accessibility + SEO plugins present (auto-installed by default),
    required page structure, plugin-count speed budget, alt-text sample.
    Report-only for what it can't fix — missing pages are surfaced, never
    auto-created empty."""
    connection = _get_connection(client_id)
    if not connection:
        return {"connected": False}
    site_url, username, app_password = _creds(connection)
    report = {"connected": True, "site_url": site_url, "issues": [], "fixed": []}

    # 1+2. Plugins: accessibility + SEO present; count within the speed budget
    try:
        if auto_install_plugins:
            a11y = install_accessibility_plugin(client_id)
            if a11y.get("plugin"):
                report["fixed"].append(f"installed accessibility plugin {a11y['plugin']}")
            elif not a11y.get("success"):
                report["issues"].append("accessibility plugin missing and install failed")
            seo = install_seo_plugin(client_id)
            if seo.get("plugin"):
                report["fixed"].append(f"installed SEO plugin {seo['plugin']}")
            elif not seo.get("success"):
                report["issues"].append("SEO plugin missing and install failed")
        active = [p for p in wp.list_plugins(site_url, username, app_password)
                  if p.get("status") == "active"]
        if len(active) > MAX_ACTIVE_PLUGINS:
            report["issues"].append(
                f"{len(active)} active plugins (speed budget: {MAX_ACTIVE_PLUGINS}) — "
                "deactivate what isn't earning its weight")
    except wp.WordPressError as e:
        report["issues"].append(f"plugin checks failed: {e}")

    # 3. Required page structure (home = WP front page, always exists)
    try:
        pages = wp.list_content(site_url, username, app_password, "page", limit=50)
        haystacks = [f"{(p.get('title') or {}).get('rendered', '')} {p.get('slug', '')}".lower()
                     for p in pages]
        for page_key, keywords in REQUIRED_PAGES.items():
            if not any(k.lower() in haystack for k in keywords for haystack in haystacks):
                report["issues"].append(f"required page missing: {page_key} "
                                        f"(expected one of: {', '.join(keywords[:2])}...)")
    except wp.WordPressError as e:
        report["issues"].append(f"page-structure check failed: {e}")

    # 4. Alt text on media (sample of recent uploads)
    try:
        media = wp.list_media(site_url, username, app_password, limit=MEDIA_ALT_SAMPLE)
        missing = [m["id"] for m in media
                   if str(m.get("mime_type", "")).startswith("image/") and not m.get("alt_text")]
        if missing:
            report["issues"].append(f"{len(missing)} of last {len(media)} media items "
                                    f"missing alt text (ids: {missing[:5]}...) — fix via update_alt_text")
    except wp.WordPressError as e:
        report["issues"].append(f"media alt-text check failed: {e}")

    # 5. Tracking tags (GA4 / Meta Pixel / GTM) — REPORT-ONLY here: unlike the
    # plugin installs above, fixing this needs per-client IDs (a GTM container,
    # a GA4 property, the client's own pixel) that no standing check can
    # invent. Gaps surface as issues; installation is the explicit
    # install_tracking_tags() call once the IDs exist. This is a data-quality
    # gate for budget_agent's cross-platform comparison — untracked
    # conversions make cost-per-conversion comparisons quietly dishonest.
    try:
        tracking = get_tracking_status(client_id)
        report["tracking"] = tracking
        for issue in tracking.get("issues", []):
            report["issues"].append(f"tracking: {issue}")
    except Exception as e:
        report["issues"].append(f"tracking-tag check failed: {e}")

    # 6. Lead capture — REPORT-ONLY here, same reasoning as the tracking tags
    # above but for a different reason: installing edits a PAGE's content, and
    # a standing scan that rewrites pages on a site the client connected
    # themselves is too much power for a check. provision_site does the
    # installing (sites we built); this only ever tells the truth about it.
    try:
        capture = get_lead_capture_status(client_id)
        report["lead_capture"] = capture
        for issue in capture.get("issues", []):
            report["issues"].append(f"lead capture: {issue}")
    except Exception as e:
        report["issues"].append(f"lead-capture check failed: {e}")

    _log_activity(client_id, "website_standards_check",
                  {"issues": report["issues"], "fixed": report["fixed"]})
    if report["issues"]:
        agent_alert(AGENT_NAME, [f"client {client_id}: site standards issues on "
                                 f"{site_url}: {'; '.join(report['issues'])}"])
    log_step(AGENT_NAME, "standards_check",
             f"client {client_id}: {len(report['issues'])} issues, {len(report['fixed'])} fixed")
    return report


# ─── Tracking tags: GA4 / Meta Pixel / GTM (audit + install) ─────────────────
# Architecture decision (2026-07-23, researched against current practice):
# GTM-FIRST. One GTM container installed once on the site; GA4, Meta Pixel
# (Meta now ships an official GTM template), and anything future are then
# configured INSIDE GTM with no further site changes. Direct gtag/fbevents
# injection is supported below as the fallback for clients who already have
# IDs but no GTM container. Conversion-EVENT configuration (making a lead
# form submission actually fire as a conversion) happens inside GTM / the
# platforms and is NOT automatable from here in v1 — see the website skill's
# tracking section for the honest v1-vs-deferred split.

_GTM_RE = re.compile(r"GTM-[A-Z0-9]{4,10}")
_GA4_RE = re.compile(r"G-[A-Z0-9]{6,14}")
_PIXEL_INIT_RE = re.compile(r"fbq\(\s*['\"]init['\"]\s*,\s*['\"](\d{5,20})['\"]")

TRACKING_WIDGET_TITLE = "uallak tracking"


def _detect_tracking_tags(html: str) -> dict:
    """What's actually present in the homepage HTML a visitor receives.
    Regex-based, same deliberate simplicity as content_quality_issues — the
    standard snippets (gtm.js, gtag/js, fbevents.js) are what we're looking
    for; a headless/proxied tag setup would need a real browser to verify
    and honestly reports as not-detected here."""
    gtm = _GTM_RE.search(html) if "googletagmanager.com" in html else None
    ga4 = _GA4_RE.search(html) if ("gtag/js" in html or "gtag(" in html) else None
    pixel = _PIXEL_INIT_RE.search(html) if ("connect.facebook.net" in html or "fbq(" in html) else None
    return {
        "gtm_container_id": gtm.group(0) if gtm else None,
        "ga4_measurement_id": ga4.group(0) if ga4 else None,
        "meta_pixel_id": pixel.group(1) if pixel else None,
    }


def get_tracking_status(client_id: int) -> dict:
    """The tracking-tag audit for one managed site: what actually renders on
    the homepage vs what SHOULD be there. Meta side gets real expected-pixel
    discovery (the client's connected ad account lists its pixels); Google
    side has no equivalent (our OAuth scope covers Ads, not Analytics), so
    GA4 expectation is simply 'present or not' — stated, not guessed."""
    connection = _get_connection(client_id)
    if not connection:
        return {"connected": False}
    site_url = connection.get("account_id") or ""

    detected = _detect_tracking_tags(wp.fetch_homepage_html(site_url))
    issues = []
    if not detected["gtm_container_id"]:
        if detected["ga4_measurement_id"] or detected["meta_pixel_id"]:
            issues.append("no GTM container (tags are direct-installed — works, but GTM "
                          "is the house architecture for adding/changing tags without "
                          "site edits)")
        else:
            issues.append("no GTM container detected")
    if not detected["ga4_measurement_id"] and not detected["gtm_container_id"]:
        issues.append("no GA4 tag detected (and no GTM that could be loading one) — "
                      "Google-side conversion data for this site is not being collected")
    if not detected["meta_pixel_id"] and not detected["gtm_container_id"]:
        issues.append("no Meta Pixel detected (and no GTM that could be loading one) — "
                      "Meta-side conversion data for this site is not being collected")

    # Expected pixel: the client's own connected Meta ad account lists its
    # pixels — real discovery, so 'pixel exists but isn't installed' and
    # 'no pixel exists at all' are distinguishable, honestly.
    expected_pixels = None
    try:
        from agents.client_agent import get_accounts
        meta_row = next((a for a in get_accounts(client_id)
                         if a.get("platform") == "meta_ads" and a.get("status") == "active"), None)
        meta_token = get_client_secret(client_id, "meta_ads") if meta_row else ""
        if meta_row and meta_token:
            from core import meta_service
            expected_pixels = meta_service.get_ad_account_pixels(
                meta_token, meta_row["account_id"])
            expected_ids = {p.get("id") for p in expected_pixels}
            if detected["meta_pixel_id"] and expected_ids and detected["meta_pixel_id"] not in expected_ids:
                issues.append(f"installed Meta Pixel {detected['meta_pixel_id']} does not "
                              f"match any pixel on the client's own ad account "
                              f"({sorted(expected_ids)}) — possibly a previous agency's pixel")
            if not detected["meta_pixel_id"] and not detected["gtm_container_id"] and expected_ids:
                issues.append(f"client's ad account has pixel(s) {sorted(expected_ids)} "
                              "ready to install")
    except Exception as e:
        log_step(AGENT_NAME, "tracking_status",
                 f"client {client_id}: pixel discovery failed (degrading): {e}")

    # GTM detected -> GA4/pixel may fire from inside the container, which
    # homepage-HTML inspection cannot see into. Say so instead of guessing.
    note = None
    if detected["gtm_container_id"] and not (detected["ga4_measurement_id"]
                                             and detected["meta_pixel_id"]):
        note = ("GTM container present — GA4/Pixel may be configured inside it, which "
                "static HTML inspection can't verify. Confirm in the GTM workspace; "
                "'not detected' for GA4/Pixel is NOT conclusive when GTM is present.")

    # Conversion events: REAL verification when the client's GTM API consent
    # exists (reads the PUBLISHED container version) — the honest note stays
    # only for clients without that consent.
    conversion = None
    try:
        conversion = get_conversion_tracking_status(client_id)
        if conversion.get("gtm_api_connected") and not conversion.get("configured_live"):
            issues.append("no lead conversion event live in GTM — "
                          "cost-per-conversion data from this site is missing "
                          "(configure via POST /api/website/configure-conversion)")
    except Exception as e:
        log_step(AGENT_NAME, "tracking_status",
                 f"client {client_id}: conversion status failed (degrading): {e}")

    conversion_note = (
        "Conversion-event status is VERIFIED (see conversion_tracking — read from the "
        "published GTM container)." if (conversion or {}).get("gtm_api_connected") else
        "This audit verifies tag PRESENCE only. Whether a lead/conversion event actually "
        "fires needs the client's GTM API consent (the dashboard's measurement link) — "
        "until then it's a known gap, and budget_agent's cost-per-conversion comparison "
        "is only as good as these events.")

    return {"connected": True, "site_url": site_url, "detected": detected,
            "expected_meta_pixels": expected_pixels, "issues": issues, "note": note,
            "conversion_tracking": conversion,
            "conversion_events_note": conversion_note}


# ─── Conversion-event configuration (GTM API — closes the v1 tracking gap) ──

GTM_PLATFORM = "google_tagmanager"
# GA4 event names we accept as "a lead conversion is configured" when
# verifying someone else's existing setup — generate_lead is what WE create
# (GA4's own recommended event, importable by Google Ads as a conversion)
LEAD_EVENT_NAMES = {"generate_lead", "form_submit", "submit_lead_form", "lead", "contact"}


def _gtm_connection(client_id: int) -> dict:
    rows = (_db().table("client_accounts").select("*")
            .eq("client_id", client_id).eq("platform", GTM_PLATFORM)
            .eq("status", "active").order("id", desc=True).limit(1).execute().data)
    return hydrate(rows[0]) if rows else {}


def gtm_missing_scopes(client_id: int) -> list:
    """GTM scopes the client's STORED grant lacks; [] when there is no GTM
    connection or the grant covers gtm_service.GTM_SCOPES. The authority is
    the scope list recorded at consent (gtm_api_connected, since
    2026-10-17). A connection with no recorded list predates the
    tagmanager.edit.containerversions scope, so it lacks it by construction —
    publishing would 403 — and the client must reconnect."""
    from core import gtm_service as gtm
    if not _gtm_connection(client_id).get("access_token"):
        return []
    rows = (_db().table("client_activity").select("details")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", "gtm_api_connected")
            .order("created_at", desc=True).limit(1).execute().data or [])
    recorded = (rows[0].get("details") or {}).get("scopes") if rows else None
    if recorded is None:
        return [s for s in gtm.GTM_SCOPES if s.endswith("tagmanager.edit.containerversions")]
    return gtm.missing_scopes(recorded)


def get_conversion_tracking_status(client_id: int) -> dict:
    """Is a lead conversion event ACTUALLY LIVE in the client's GTM
    container? Reads the PUBLISHED container version (workspace contents are
    drafts — a configured-but-unpublished tag fires nothing, and reporting
    it as working would be exactly the false confidence this feature exists
    to kill). Requires the client's GTM API connection (separate OAuth)."""
    from core import gtm_service as gtm

    conn = _gtm_connection(client_id)
    if not conn.get("access_token"):
        return {"gtm_api_connected": False,
                "note": "GTM API not connected — conversion-event verification needs the "
                        "client's Tag Manager consent (the dashboard's measurement link)"}

    refresh_token, container_path = conn["access_token"], conn["account_id"]
    live = gtm.get_live_version(refresh_token, container_path)
    if not live:
        return {"gtm_api_connected": True, "configured_live": False,
                "issue": "container has NO published version at all — nothing in it "
                         "(tags, triggers) is running on the site yet"}

    tags = live.get("tag") or []
    triggers = {t.get("triggerId"): t for t in (live.get("trigger") or [])}
    lead_tags, click_tags = [], {}
    for tag in tags:
        if tag.get("type") != "gaawe" or tag.get("paused"):
            continue
        params = {p.get("key"): p.get("value") for p in (tag.get("parameter") or [])}
        event = (params.get("eventName") or "").lower()
        firing = [triggers.get(tid, {}).get("type", "unknown")
                  for tid in (tag.get("firingTriggerId") or [])]
        if event in LEAD_EVENT_NAMES:
            lead_tags.append({"tag_name": tag.get("name"), "event_name": params.get("eventName"),
                              "measurement_id": params.get("measurementIdOverride", ""),
                              "trigger_types": firing})
        elif event == gtm.PURCHASE_EVENT:
            continue                         # judged as a whole by gtm.purchase_live below
        elif event in gtm.CLICK_EVENT_NAMES:
            click_tags.setdefault(gtm.CLICK_EVENT_NAMES[event], []).append(
                {"tag_name": tag.get("name"), "event_name": event, "trigger_types": firing})
    # Store purchase (store_sales): live only when the WHOLE path is in the
    # published version — trigger with its once-per-order filter, the four
    # variables, the tag with transaction_id/value/currency (gtm.purchase_live)
    purchase = gtm.purchase_live(live)
    live_types = ((["form_submit"] if lead_tags else []) + sorted(click_tags)
                  + (["store_sales"] if purchase["live"] else []))
    return {
        "gtm_api_connected": True,
        "configured_live": bool(lead_tags),
        "lead_event_tags": lead_tags,
        # WhatsApp / phone click tags live in the PUBLISHED version (core/conversion_types)
        "click_event_tags": click_tags,
        "purchase_event": purchase,
        # Our own purchase record (core/store_purchases) on the same trigger
        "purchase_record": gtm.purchase_beacon_live(live),
        "live_types": live_types,
        "live_version_name": live.get("name", ""),
        "note": (None if lead_tags else
                 "published container has no GA4 lead-event tag — conversion data from "
                 "this site is NOT being collected; run configure_lead_conversion"),
    }


def gtm_failure_reason(error: Exception) -> str:
    """A failed GTM write → the short code the chat explains in plain words
    (core/agent_actions configure_conversion refusals). gtm_error,
    gtm_api_disabled and gtm_compiler_error are ours to fix (alerted)."""
    from core import gtm_service as gtm
    if isinstance(error, gtm.GtmWorkspaceBusy):
        return "gtm_workspace_busy"
    if isinstance(error, gtm.GtmForeignEntity):
        return "gtm_foreign_entity"
    if isinstance(error, gtm.GtmCompilerError):
        return "gtm_compiler_error"
    if isinstance(error, gtm.GtmApiError):
        if error.google_reason in ("SERVICE_DISABLED", "accessNotConfigured"):
            return "gtm_api_disabled"
        if error.google_reason == "ACCESS_TOKEN_SCOPE_INSUFFICIENT" or error.status == 401:
            return "gtm_reconnect_needed"
        if error.status == 403:
            # The Google user who connected lacks Edit/Publish on this container
            return "gtm_no_permission"
    if "invalid_grant" in str(error):
        return "gtm_reconnect_needed"
    return "gtm_error"


# Failures that are ours, not the client's: one automatic retry, then an alert
GTM_RETRYABLE = ("gtm_error", "gtm_api_disabled", "gtm_compiler_error")


def _failed_path(error: Exception) -> str:
    """The Tag Manager path a GtmApiError names ("GTM POST <path> failed: ...")."""
    parts = str(error).split()
    return parts[2] if len(parts) > 2 and parts[0] == "GTM" else ""


def _undo_gtm_drafts(client_id: int, refresh_token: str, workspace: str, ours: bool, created: list):
    """After a failed run, leave the container as it was: our own workspace is
    deleted whole; in a shared workspace only the trigger/tag we created are.
    Best effort — a cleanup failure is logged, never raised."""
    from core import gtm_service as gtm
    try:
        if ours and workspace:
            gtm.delete_workspace(refresh_token, workspace)
        else:
            for path in reversed([p for p in created if p]):
                gtm.delete_entity(refresh_token, path)
    except Exception as e:
        log_step(AGENT_NAME, "configure_lead_conversion",
                 f"client {client_id}: cleanup after failure incomplete: {e}")


def _gtm_types(client_id: int, types) -> list:
    """The client's conversion types that Tag Manager measures, in order.
    store_sales = the purchase event on the order-received page (WHERE an
    order came from; the sale itself is read from the store). With no explicit
    `types`, the client's OWN choice — and an unreadable choice sets up
    NOTHING (never the form_submit default: a store-only client must never
    get a lead trigger from a failed read)."""
    from core import conversion_types
    if types is None:
        return conversion_types.gtm_types_for(client_id)
    try:
        types = conversion_types.clean(types)
    except ValueError:
        return []
    return [t for t in types if t in conversion_types.GTM_TYPES]


def purchase_record_url(client_id: int) -> str:
    """Our public purchase-record endpoint for THIS client (core/store_purchases),
    with its purpose-bound token — what the record tag in their container posts to."""
    import os
    from core.session import create_store_purchase_token
    base = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")
    return f"{base}/api/store/purchase/{create_store_purchase_token(client_id)}"


def _gtm_preflight(client_id: int, ga4_measurement_id: str, types) -> dict:
    """Every guard that runs BEFORE anything is read from or written to the
    container's workspaces: {"refuse": result} or the context the plan and
    the write share (wanted / pending types, grant, container, GA4 id,
    status, store endpoint). Shared by the dry run and the real run, so the
    two can never disagree on a guard."""
    from core import gtm_service as gtm

    wanted = _gtm_types(client_id, types)
    if not wanted:
        return {"refuse": {"success": False, "reason": "no_gtm_types", "errors": [
            "none of this client's conversion types is measured in Tag Manager "
            "(or the client's choice could not be read — nothing is assumed)"]}}

    conn = _gtm_connection(client_id)
    if not conn.get("access_token"):
        return {"refuse": {"success": False, "reason": "gtm_not_connected",
                           "errors": ["GTM API not connected for this client"]}}
    # Refuse BEFORE creating anything: without every scope the trigger and tag
    # would be created and then publish would 403, leaving a half-done workspace
    missing = gtm_missing_scopes(client_id)
    if missing:
        return {"refuse": {"success": False, "reason": "gtm_reconnect_needed",
                           "errors": [f"the stored GTM grant lacks {missing} — the client must reconnect "
                                      "Tag Manager from the dashboard (the card asks for it)"]}}
    # Never publish into a container the website does not load, or with a dead
    # grant (core/gtm_connection, checked fresh)
    from core import gtm_connection
    blocked = gtm_connection.publish_block_reason(client_id)
    if blocked == "gtm_container_mismatch":
        view = gtm_connection.connection_view(client_id)
        return {"refuse": {"success": False, "reason": blocked,
                           "errors": [f"the connected container ({view['container'].get('public_id') or '?'}) "
                                      f"is not the one the website loads ({view['site'].get('gtm_id') or '?'}) — "
                                      "the client must choose the right container (החלפת קונטיינר) first"]}}
    if blocked == "gtm_token_dead":
        return {"refuse": {"success": False, "reason": blocked,
                           "errors": ["the stored Tag Manager grant no longer works (invalid_grant) — the "
                                      "client must reconnect Tag Manager from the dashboard"]}}

    ga4_measurement_id = (ga4_measurement_id or "").strip()
    if not ga4_measurement_id:
        # Fall back to what the site itself declares (direct-installed GA4)
        site = _get_connection(client_id)
        if site.get("account_id"):
            try:
                detected = _detect_tracking_tags(wp.fetch_homepage_html(site["account_id"]))
                ga4_measurement_id = detected.get("ga4_measurement_id") or ""
            except Exception:
                pass
    if not ga4_measurement_id:
        return {"refuse": {"success": False, "reason": "no_ga4_id", "errors": [
            "no ga4_measurement_id given and none detectable on the site — a GA4 "
            "property id (G-...) is required for the event tag"]}}

    status = get_conversion_tracking_status(client_id)
    live_types = set(status.get("live_types") or [])
    if status.get("configured_live"):
        live_types.add("form_submit")
    # store_sales already live but published before our own purchase record
    # existed (2026-11-07): run the purchase path again — every object is
    # found by name and reused, so only the record tag is added
    record_missing = ("store_sales" in wanted and "store_sales" in live_types
                      and not (status.get("purchase_record") or {}).get("live"))
    pending = [t for t in wanted if t not in live_types or (t == "store_sales" and record_missing)]
    if not pending:
        return {"refuse": {"success": False, "reason": "already_live", "errors": [
            f"every requested conversion type ({wanted}) is already live in the published "
            f"container (lead tags: {[t['tag_name'] for t in status.get('lead_event_tags') or []]}) — "
            "configuring another would double-count; change the existing one in GTM instead"]}}

    # Store purchase: the order-received page must be one we can recognise
    # (the store's own endpoint setting). If it isn't, NOTHING is written —
    # the client is told the one small setting to fix (store_order_page_unknown)
    endpoint = {}
    if "store_sales" in pending:
        from agents import store_agent
        endpoint = store_agent.order_received_endpoint(client_id)
        if endpoint.get("problem"):
            return {"refuse": {"success": False, "reason": "store_order_page_unknown", "errors": [
                f"the store's order-received endpoint is {endpoint['problem']} — the purchase "
                "trigger has no page to listen on; the client is asked to set it, nothing was written"]}}
    return {"wanted": wanted, "pending": pending, "status": status, "endpoint": endpoint,
            "ga4": ga4_measurement_id, "refresh_token": conn["access_token"],
            "container_path": conn["account_id"]}


# ─── Dry run: the exact plan, nothing written (docs/GTM-SAFETY.md) ──────────

def _container_label(client_id: int, container_path: str) -> dict:
    """{path, public_id, name, account} for the card — from the connection
    view (core/gtm_connection, its own cache); the account id from the path
    when no name is known. Never raises."""
    import re as _re
    account = (_re.match(r"accounts/(\d+)", container_path or "") or [None, ""])[1]
    out = {"path": container_path, "public_id": "", "name": "", "account": account}
    try:
        from core import gtm_connection
        view = gtm_connection.connection_view(client_id) or {}
        if (view.get("container_path") or container_path) == container_path:
            box = view.get("container") or {}
            out.update(public_id=str(box.get("public_id") or ""), name=str(box.get("name") or ""),
                       account=str(box.get("account_name") or account))
    except Exception:
        pass
    return out


def _skipped_because(live: dict, skipped: list, status: dict) -> list:
    """For each wanted type already live: the EXISTING live tags that made us
    skip it (never a second tag — that would double-count)."""
    from core import gtm_service as gtm
    out = []
    for kind in skipped:
        if kind == "form_submit":
            names = [t.get("tag_name") for t in status.get("lead_event_tags") or []]
        elif kind in gtm.CLICK_CONVERSIONS:
            names = [t.get("tag_name") for t in (status.get("click_event_tags") or {}).get(kind) or []]
        else:
            # store_sales is "live" only through OUR set (gtm.purchase_live) —
            # someone else's purchase tag never skips it
            names = [t.get("name") for t in live.get("tag") or []
                     if t.get("name") in (gtm.PURCHASE["tag"], gtm.PURCHASE_BEACON["tag"])]
        out.append({"type": kind, "tags": [str(n) for n in names if n][:10]})
    return out


def _plan_signature(plan: dict) -> str:
    """What the client approves, fingerprinted: container, GA4 id, types,
    every entity + action, and the rollback point. A click on a card whose
    plan no longer matches the container is refused (gtm_plan_changed)."""
    import hashlib
    import json
    core_fields = {k: plan.get(k) for k in ("container_path", "ga4_measurement_id", "types", "entities",
                                            "method", "remove", "restore", "target_version")}
    core_fields["rollback"] = (plan.get("rollback_point") or {}).get("version_id", "")
    core_fields["live"] = (plan.get("live_version") or {}).get("version_id", "")
    return hashlib.sha256(json.dumps(core_fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _build_plan(client_id: int, ctx: dict) -> dict:
    """READ-ONLY. The live version, the entities per pending type, our
    leftover workspace's own changes (it would be reused), the skipped types
    and their live tags, the rollback point. Raises on a Tag Manager read error."""
    from core import gtm_service as gtm
    rt, path, pending = ctx["refresh_token"], ctx["container_path"], ctx["pending"]
    live = gtm.get_live_version(rt, path)
    record_url = purchase_record_url(client_id) if "store_sales" in pending else ""
    # Store sales next to someone else's GA4 purchase tag: our set (variables,
    # trigger, record tag) is added, their tags are left untouched, and NO
    # second GA4 purchase tag is added (it would double every order)
    ga4_purchase = gtm.purchase_ga4_tag_wanted(live)
    entities = gtm.plan_entities(live, pending, ctx["ga4"],
                                 (ctx.get("endpoint") or {}).get("slug") or gtm.DEFAULT_ORDER_RECEIVED_ENDPOINT,
                                 record_url, ga4_purchase=ga4_purchase)
    foreign = [f"{e['kind']}: {e['name']}" for e in entities
               if e["kind"] != "built_in_variable" and not gtm.is_ours(e["name"])]
    leftover = gtm.find_named(gtm.list_workspaces(rt, path), gtm.WORKSPACE_NAME)
    if leftover.get("path"):
        # Our own workspace from an earlier run would be synced and REUSED:
        # anything someone else put in it would be published with ours
        foreign += gtm.workspace_foreign_changes(rt, leftover["path"])
    plan = {"container_path": path, "container": _container_label(client_id, path),
            "workspace": {"name": gtm.WORKSPACE_NAME, "reused": bool(leftover.get("path"))},
            "ga4_measurement_id": ctx["ga4"], "types": list(pending),
            "skipped": _skipped_because(live, [t for t in ctx["wanted"] if t not in pending], ctx["status"]),
            "entities": entities, "version_name": gtm.VERSION_NAME,
            "rollback_point": {"version_id": str(live.get("containerVersionId") or ""),
                               "name": str(live.get("name") or "")},
            # Read only, shown, never touched (docs/GTM-SAFETY.md §6)
            "needs_review": gtm.tags_needing_review(live)[:10]}
    if "store_sales" in pending:
        plan["purchase"] = {"ga4_tag": ga4_purchase, "mode": "ga4" if ga4_purchase else "record_only",
                            "existing": gtm.existing_purchase_tags(live)[:20]}
    plan["signature"] = _plan_signature(plan)
    return {"plan": plan, "foreign": foreign, "live": live}


def _plan_read_reason(error: Exception) -> str:
    reason = gtm_failure_reason(error)
    return "gtm_plan_unreadable" if reason in GTM_RETRYABLE else reason


def _foreign_refusal(client_id: int, foreign: list, where: str) -> dict:
    agent_alert(AGENT_NAME, [f"client {client_id}: Tag Manager {where} refused — it would touch entities "
                             f"not named 'uallak — ...': {foreign[:5]}"])
    return {"success": False, "reason": "gtm_foreign_entity",
            "errors": [f"refused: the plan touches entities that are not ours ({foreign[:5]})"]}


def plan_lead_conversion(client_id: int, ga4_measurement_id: str = "", types=None) -> dict:
    """The DRY RUN of configure_lead_conversion: the same guards, then the
    exact plan computed from reads only — nothing is created, changed or
    published. {"success": True, "plan": {...}} or the same refusal the
    real run would give. The approval card shows this plan, and the click
    runs only if the container still matches it (signature)."""
    pre = _gtm_preflight(client_id, ga4_measurement_id, types)
    if "refuse" in pre:
        return pre["refuse"]
    try:
        built = _build_plan(client_id, pre)
    except Exception as e:
        reason = _plan_read_reason(e)
        if reason == "gtm_plan_unreadable":
            log_step(AGENT_NAME, "plan_lead_conversion", f"client {client_id}: plan read failed: {str(e)[:200]}")
        return {"success": False, "reason": reason, "errors": [str(e)]}
    if built["foreign"]:
        return _foreign_refusal(client_id, built["foreign"], "plan")
    return {"success": True, "plan": built["plan"]}


def configure_lead_conversion(client_id: int, ga4_measurement_id: str = "", types=None,
                              expected_plan: dict = None, via: str = "direct") -> dict:
    """Conversion configuration in the client's Tag Manager, PER CLIENT
    (core/conversion_types — `types` defaults to the client's own choice):
    - form_submit: standard HTML form submission → GA4 'generate_lead' (the
      original v1 behaviour, unchanged);
    - whatsapp_click: a click on a wa.me / api.whatsapp.com / whatsapp:// link
      → GA4 'click_whatsapp';
    - phone_click: a click on a tel: link → GA4 'click_to_call';
    - store_sales: the store's order-received page → GA4 'purchase', once per
      order (gtm_service PURCHASE: order id from the page address, total and
      currency when the page or dataLayer has them, refresh never re-counts),
      plus OUR purchase record tag on the same trigger (core/store_purchases:
      order number / total / currency to our endpoint — how אורי answers
      "how many orders" with no store login); the live version is read back
      to VERIFY both after publishing.
    Created in our own workspace and PUBLISHED (a draft fires nothing).
    Idempotent: a type already live in the published container is skipped
    (a second lead tag would double-count every lead), and every GTM object is
    found by NAME and reused/updated before anything is created, so a re-run
    never duplicates. A failure that is ours is retried once, then alerted.
    Known limit, stated: GTM's built-in Form Submission trigger catches
    standard submits; heavily-AJAXed form builders need a custom-event
    trigger — flagged follow-up, not silently attempted.

    Safety (2026-11-11, docs/GTM-SAFETY.md): the dry-run plan is computed
    first (same reads as plan_lead_conversion) and the run is REFUSED when it
    would touch an entity not named "uallak — ..." (gtm_foreign_entity, admin
    alert) or, with `expected_plan` (the approval card's), when the container
    no longer matches what the client approved (gtm_plan_changed). The live
    version before the publish is saved in the activity row (the rollback
    point, revert_conversion). `via`: card | admin_key | control_room |
    direct — anything but the card first logs gtm_publish_without_card."""
    from core import gtm_service as gtm

    pre = _gtm_preflight(client_id, ga4_measurement_id, types)
    if "refuse" in pre:
        return pre["refuse"]
    wanted, pending, endpoint = pre["wanted"], pre["pending"], pre["endpoint"]
    ga4_measurement_id = pre["ga4"]
    refresh_token, container_path = pre["refresh_token"], pre["container_path"]
    try:
        built = _build_plan(client_id, pre)
    except Exception as e:
        return {"success": False, "reason": _plan_read_reason(e), "errors": [str(e)]}
    if built["foreign"]:
        return _foreign_refusal(client_id, built["foreign"], "publish")
    plan = built["plan"]
    # The plan decides: our own GA4 purchase tag, or record only next to theirs
    purchase_mode = (plan.get("purchase") or {}).get("mode", "ga4")
    if expected_plan is not None and (expected_plan or {}).get("signature") != plan["signature"]:
        return {"success": False, "reason": "gtm_plan_changed", "plan": plan,
                "errors": ["the container changed since the plan was approved — nothing was written"]}
    if via != "card":
        # The card is the client's publish path; anything else leaves a trace
        _log_activity(client_id, "gtm_publish_without_card",
                      {"via": via, "container_path": container_path,
                       "container_public_id": plan["container"].get("public_id", ""),
                       "types": pending, "plan_signature": plan["signature"],
                       "entities": plan["entities"]})
    log_step(AGENT_NAME, "configure_lead_conversion",
             f"client {client_id}: {container_path} → {ga4_measurement_id} for {pending}")

    def ensure_purchase(workspace: str, created: list) -> dict:
        variables = timed_step(AGENT_NAME, "gtm_ensure_variables",
                               lambda: gtm.ensure_purchase_variables(refresh_token, workspace, endpoint["slug"]))
        for var, outcome in variables.values():
            if outcome == "created":
                created.append(var.get("path", ""))
        trigger, trigger_outcome = timed_step(AGENT_NAME, "gtm_ensure_trigger",
                                              lambda: gtm.ensure_purchase_trigger(refresh_token, workspace))
        if trigger_outcome == "created":
            created.append(trigger.get("path", ""))
        tag, tag_outcome = None, "skipped_existing_ga4_purchase"
        if purchase_mode == "ga4":
            tag, tag_outcome = timed_step(AGENT_NAME, "gtm_ensure_tag",
                                          lambda: gtm.ensure_purchase_tag(refresh_token, workspace, ga4_measurement_id,
                                                                          trigger["triggerId"]))
            if tag_outcome == "created":
                created.append(tag.get("path", ""))
        # Our own record of the order (core/store_purchases): same trigger,
        # order number / total / currency only, to our endpoint
        record, record_outcome = timed_step(AGENT_NAME, "gtm_ensure_purchase_record",
                                            lambda: gtm.ensure_purchase_beacon_tag(
                                                refresh_token, workspace, purchase_record_url(client_id),
                                                trigger["triggerId"]))
        if record_outcome == "created":
            created.append(record.get("path", ""))
        # record_only: OUR tag for this type is the record tag (it sends only to our endpoint)
        return {"trigger": trigger, "tag": tag or record, "trigger_outcome": trigger_outcome,
                "tag_outcome": tag_outcome,
                "record_outcome": record_outcome,
                "variables": {name: outcome for name, (_v, outcome) in variables.items()}}

    def ensure_type(workspace: str, kind: str, created: list) -> dict:
        if kind == "store_sales":
            return ensure_purchase(workspace, created)
        if kind == "form_submit":
            trigger, trigger_outcome = timed_step(
                AGENT_NAME, "gtm_ensure_trigger",
                lambda: gtm.ensure_form_submit_trigger(refresh_token, workspace))
        else:
            trigger, trigger_outcome = timed_step(
                AGENT_NAME, "gtm_ensure_trigger",
                lambda: gtm.ensure_click_trigger(refresh_token, workspace, kind))
        if trigger_outcome == "created":
            created.append(trigger.get("path", ""))
        if kind == "form_submit":
            tag, tag_outcome = timed_step(AGENT_NAME, "gtm_ensure_tag",
                                          lambda: gtm.ensure_ga4_lead_event_tag(
                                              refresh_token, workspace, ga4_measurement_id,
                                              trigger["triggerId"]))
        else:
            spec = gtm.CLICK_CONVERSIONS[kind]
            tag, tag_outcome = timed_step(AGENT_NAME, "gtm_ensure_tag",
                                          lambda: gtm.ensure_ga4_event_tag(
                                              refresh_token, workspace, ga4_measurement_id,
                                              trigger["triggerId"], spec["event"], spec["tag"]))
        if tag_outcome == "created":
            created.append(tag.get("path", ""))
        return {"trigger": trigger, "tag": tag, "trigger_outcome": trigger_outcome, "tag_outcome": tag_outcome}

    def attempt():
        workspace, ours, created = "", False, []
        try:
            # Our own workspace: the published version carries ONLY our
            # triggers and tags, never someone's drafts (gtm_service.lead_workspace).
            # Every trigger and tag is looked up by NAME and reused/updated — a
            # workspace is based on the live version, so an earlier run's
            # trigger may already be there (the "duplicate name" 400).
            workspace, ours = gtm.lead_workspace(refresh_token, container_path)
            if any(k in gtm.CLICK_CONVERSIONS for k in pending):
                timed_step(AGENT_NAME, "gtm_click_url_variable",
                           lambda: gtm.ensure_click_url_variable(refresh_token, workspace))
            per_type = {kind: ensure_type(workspace, kind, created) for kind in pending}
            published = timed_step(AGENT_NAME, "gtm_publish",
                                   lambda: gtm.publish_workspace(refresh_token, workspace))
            first = per_type[pending[0]]
            return {"trigger": first["trigger"], "tag": first["tag"], "published": published,
                    "per_type": per_type,
                    "outcomes": {kind: {"trigger": v["trigger_outcome"], "tag": v["tag_outcome"]}
                                 for kind, v in per_type.items()}}
        except Exception as e:
            _undo_gtm_drafts(client_id, refresh_token, workspace, ours, created)
            return {"error": e}

    # Ours to fix (not the client's): retried once, then ONE admin alert. The
    # error text never reaches the client — agent_actions shows its plain line.
    first = attempt()
    done = first
    if "error" in first and gtm_failure_reason(first["error"]) in GTM_RETRYABLE:
        log_step(AGENT_NAME, "configure_lead_conversion",
                 f"client {client_id}: retrying once after {gtm_failure_reason(first['error'])}")
        done = attempt()
    if "error" in done:
        e = done["error"]
        reason = gtm_failure_reason(e)
        if reason in GTM_RETRYABLE:
            agent_alert(AGENT_NAME, [f"client {client_id}: GTM conversion configuration failed twice "
                                     f"({reason}): {str(e)[:300]}"])
        elif reason == "gtm_reconnect_needed":
            # The scope pre-check passed, yet Google refused a scope / the grant
            # mid-run: OURS to look at (the recorded scopes were wrong). The
            # drafts are already undone; the client only gets the one calm
            # "one more permission" card — never this text.
            agent_alert(AGENT_NAME, [f"client {client_id}: Tag Manager refused the stored grant mid-run "
                                     f"(scope pre-check passed; needed {gtm.required_scope(_failed_path(e))}): "
                                     f"{str(e)[:200]}"])
        elif reason == "gtm_foreign_entity":
            # The workspace held someone else's change at publish time: our
            # drafts are undone, nothing went live
            agent_alert(AGENT_NAME, [f"client {client_id}: Tag Manager publish refused — the workspace held "
                                     f"changes not named 'uallak — ...': {str(e)[:300]}"])
        return {"success": False, "reason": reason, "errors": [str(e)]}

    trigger, tag, published = done["trigger"], done["tag"], done["published"]
    version = (published.get("containerVersion") or {})
    events = {"form_submit": "generate_lead",
              # record_only: no GA4 event from us — their GA4 purchase tag already sends one
              "store_sales": gtm.PURCHASE_EVENT if purchase_mode == "ga4" else "purchase_record",
              **{k: v["event"] for k, v in gtm.CLICK_CONVERSIONS.items()}}
    # The purchase path is VERIFIED after publishing: read back the live
    # version and check every piece is there (gtm.purchase_live). Not proven
    # → never called live; one admin alert, the client gets the honest line.
    purchase_check = record_check = None
    if "store_sales" in pending:
        try:
            published_live = gtm.get_live_version(refresh_token, container_path)
            purchase_check = gtm.purchase_live(published_live)
            record_check = gtm.purchase_beacon_live(published_live)
        except Exception as e:
            purchase_check = {"live": False, "missing": [f"read_failed:{type(e).__name__}"]}
            record_check = {"live": False, "missing": purchase_check["missing"]}
        if not purchase_check["live"]:
            agent_alert(AGENT_NAME, [f"client {client_id}: store purchase tracking published but the live "
                                     f"version check failed (missing {purchase_check['missing']})"])
        elif not record_check["live"]:
            agent_alert(AGENT_NAME, [f"client {client_id}: our purchase record tag is not in the live "
                                     f"version (missing {record_check['missing']})"])
    _log_activity(client_id, "website_conversion_configured",
                  {"ga4_measurement_id": ga4_measurement_id, "types": pending,
                   "skipped_already_live": [t for t in wanted if t not in pending],
                   "trigger_id": trigger.get("triggerId"), "tag_id": tag.get("tagId"),
                   "gtm_objects": done["outcomes"], "retried": done is not first,
                   **({"purchase_verified": purchase_check["live"],
                       "purchase_record_verified": record_check["live"],
                       "purchase_mode": purchase_mode,
                       "existing_purchase_tags_untouched": [t["name"] for t in
                                                            (plan.get("purchase") or {}).get("existing") or []],
                       "order_received_endpoint": endpoint.get("slug"),
                       "endpoint_source": endpoint.get("source")} if purchase_check is not None else {}),
                   # The publish record + rollback point (revert_conversion,
                   # the admin history): which container, what was live before
                   # (republished on undo), what went live, by which path
                   "via": via, "container_path": container_path,
                   "container_public_id": plan["container"].get("public_id", ""),
                   "container_name": plan["container"].get("name", ""),
                   "previous_version_id": plan["rollback_point"]["version_id"],
                   "previous_version_name": plan["rollback_point"]["name"],
                   "new_version_id": str(version.get("containerVersionId") or ""),
                   "new_version_name": version.get("name", ""),
                   "entities": plan["entities"], "plan_signature": plan["signature"]},
                  {"live_version": version.get("name", "")})
    log_step(AGENT_NAME, "configure_lead_conversion",
             f"client {client_id}: published as '{version.get('name', '')}' ({pending})")
    return {"success": True, "event_name": events[pending[0]],
            "events": [events[t] for t in pending], "types": pending,
            "skipped_already_live": [t for t in wanted if t not in pending],
            "ga4_measurement_id": ga4_measurement_id,
            "live_version": version.get("name", ""),
            "live_version_id": version.get("containerVersionId", ""),
            "previous_version_id": plan["rollback_point"]["version_id"],
            "previous_version_name": plan["rollback_point"]["name"],
            "plan": plan,
            "tag_name": tag.get("name", ""), "trigger_name": trigger.get("name", ""),
            "tag_names": [v["tag"].get("name", "") for v in done["per_type"].values()],
            "purchase_verified": purchase_check["live"] if purchase_check is not None else None,
            "purchase_record_verified": record_check["live"] if record_check is not None else None,
            "purchase_mode": purchase_mode if "store_sales" in pending else None,
            "note": (f"Now firing {[events[t] for t in pending]}. Remaining manual "
                     "platform steps: mark them as key events in GA4 and import them as "
                     "conversion actions in Google Ads (no public API for either from our scopes).")}


# ─── Rollback: "undo my tracking" (docs/GTM-SAFETY.md) ──────────────────────
# Two ways, chosen by what is live NOW:
# - republish: the live version is still exactly the one our publish made →
#   make the version saved before it live again (GTM edits nothing; the
#   container is back to how it was, other names untouched by construction),
#   provided every non-uallak entity is identical in both versions;
# - remove: anything else (someone published after us, or nothing was live
#   before) → our own workspace "uallak tracking removal", based on the live
#   version, deletes ONLY entities named "uallak — ..." and is published.
#   Refused when another entity depends on ours (it would break).

GTM_HISTORY_TYPES = ("website_conversion_configured", "gtm_conversion_reverted", "gtm_publish_without_card")


def _activity_rows(client_id: int, action_type: str, limit: int = 20) -> list:
    return (_db().table("client_activity").select("id,action_type,details,result,created_at")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME).eq("action_type", action_type)
            .order("created_at", desc=True).limit(limit).execute().data or [])


def _others(version: dict) -> set:
    """Every entity NOT ours, as (kind, name, fingerprint) — compared across
    two versions to prove a republish changes nothing of anyone else's."""
    from core import gtm_service as gtm
    return {(kind, e.get("name"), e.get("fingerprint") or "") for kind in ("tag", "trigger", "variable")
            for e in version.get(kind) or [] if not gtm.is_ours(e.get("name"))}


def _revert_preflight(client_id: int) -> dict:
    conn = _gtm_connection(client_id)
    if not conn.get("access_token"):
        return {"refuse": {"success": False, "reason": "gtm_not_connected",
                           "errors": ["GTM API not connected for this client"]}}
    missing = gtm_missing_scopes(client_id)
    if missing:
        return {"refuse": {"success": False, "reason": "gtm_reconnect_needed",
                           "errors": [f"the stored GTM grant lacks {missing}"]}}
    from core import gtm_connection
    if gtm_connection.publish_block_reason(client_id) == "gtm_token_dead":
        return {"refuse": {"success": False, "reason": "gtm_token_dead",
                           "errors": ["the stored Tag Manager grant no longer works (invalid_grant)"]}}
    return {"refresh_token": conn["access_token"], "container_path": conn["account_id"]}


def _build_revert_plan(client_id: int, ctx: dict) -> dict:
    """READ-ONLY. {"plan"} or {"refuse"}."""
    from core import gtm_service as gtm
    rt, path = ctx["refresh_token"], ctx["container_path"]
    live = gtm.get_live_version(rt, path)
    live_id = str(live.get("containerVersionId") or "")
    ours_live = gtm.ours_in(live)
    ours_published = [r for r in _activity_rows(client_id, "website_conversion_configured")
                      if (r.get("details") or {}).get("container_path") == path
                      and str((r.get("details") or {}).get("new_version_id") or "")]
    row = next((r for r in ours_published if live_id and str(r["details"]["new_version_id"]) == live_id), None)
    plan = {"container_path": path, "container": _container_label(client_id, path),
            "live_version": {"version_id": live_id, "name": str(live.get("name") or "")},
            "publish_row_id": (row or {}).get("id"), "restore": [], "target_version": {}}
    previous = str(((row or {}).get("details") or {}).get("previous_version_id") or "")
    if row and previous:
        target = gtm.get_version(rt, path, previous)
        if _others(target) == _others(live):
            before = {(e["kind"], e["name"]) for e in gtm.ours_in(target)}
            plan.update(method="republish",
                        target_version={"version_id": previous,
                                        "name": str(target.get("name") or row["details"].get("previous_version_name")
                                                    or "")},
                        remove=[e for e in ours_live if (e["kind"], e["name"]) not in before],
                        restore=[e for e in ours_live if (e["kind"], e["name"]) in before])
    if not plan.get("method"):
        if not ours_live:
            return {"refuse": {"success": False, "reason": "nothing_to_revert",
                               "errors": ["no entity named 'uallak — ...' is live in this container"]}}
        refs = gtm.references_to_ours(live)
        if refs:
            agent_alert(AGENT_NAME, [f"client {client_id}: undo of Tag Manager tracking refused — other entities "
                                     f"depend on ours: {refs[:5]}"])
            return {"refuse": {"success": False, "reason": "gtm_revert_blocked",
                               "errors": [f"entities not ours depend on ours: {refs[:5]}"]}}
        plan.update(method="remove", remove=ours_live)
    if not plan["remove"] and not plan["restore"]:
        return {"refuse": {"success": False, "reason": "nothing_to_revert",
                           "errors": ["the earlier version holds the same uallak entities — nothing to undo"]}}
    plan["signature"] = _plan_signature(plan)
    return {"plan": plan}


def plan_revert_conversion(client_id: int) -> dict:
    """The DRY RUN of revert_conversion — reads only. {"success", "plan"} or a refusal."""
    pre = _revert_preflight(client_id)
    if "refuse" in pre:
        return pre["refuse"]
    try:
        built = _build_revert_plan(client_id, pre)
    except Exception as e:
        return {"success": False, "reason": _plan_read_reason(e), "errors": [str(e)]}
    if "refuse" in built:
        return built["refuse"]
    return {"success": True, "plan": built["plan"]}


def revert_conversion(client_id: int, expected_plan: dict = None, via: str = "direct") -> dict:
    """Undo our Tag Manager tracking (see the section comment). The plan is
    recomputed and must match `expected_plan` (the card's) when given. Every
    revert is logged (gtm_conversion_reverted) with what was live before and
    after. Never touches an entity whose name lacks "uallak — "."""
    from core import gtm_service as gtm
    pre = _revert_preflight(client_id)
    if "refuse" in pre:
        return pre["refuse"]
    rt, path = pre["refresh_token"], pre["container_path"]
    try:
        built = _build_revert_plan(client_id, pre)
    except Exception as e:
        return {"success": False, "reason": _plan_read_reason(e), "errors": [str(e)]}
    if "refuse" in built:
        return built["refuse"]
    plan = built["plan"]
    if expected_plan is not None and (expected_plan or {}).get("signature") != plan["signature"]:
        return {"success": False, "reason": "gtm_plan_changed", "plan": plan,
                "errors": ["the container changed since the undo was approved — nothing was changed"]}
    if via != "card":
        _log_activity(client_id, "gtm_publish_without_card",
                      {"via": via, "operation": "revert", "container_path": path,
                       "plan_signature": plan["signature"], "method": plan["method"]})
    workspace, removed = "", []
    try:
        if plan["method"] == "republish":
            published = gtm.publish_version(rt, path, plan["target_version"]["version_id"])
            removed = plan["remove"]
        else:
            workspace, ours = gtm.lead_workspace(rt, path, name=gtm.REMOVAL_WORKSPACE_NAME)
            if not ours:
                # Deleting inside someone's default workspace could not be undone cleanly
                raise gtm.GtmWorkspaceBusy("no workspace of our own for the removal")
            removed = gtm.remove_ours(rt, workspace)
            published = gtm.publish_workspace(
                rt, workspace, gtm.REVERT_VERSION_NAME,
                notes="uallak: removes only its own entities (named 'uallak — ...'), at the client's request")
    except Exception as e:
        if workspace and plan["method"] == "remove":
            _undo_gtm_drafts(client_id, rt, workspace, True, [])
        reason = gtm_failure_reason(e)
        if reason in GTM_RETRYABLE or reason == "gtm_foreign_entity":
            agent_alert(AGENT_NAME, [f"client {client_id}: Tag Manager undo failed ({reason}): {str(e)[:300]}"])
        return {"success": False, "reason": reason, "errors": [str(e)]}
    version = published.get("containerVersion") or {}
    _log_activity(client_id, "gtm_conversion_reverted",
                  {"via": via, "method": plan["method"], "container_path": path,
                   "container_public_id": plan["container"].get("public_id", ""),
                   "container_name": plan["container"].get("name", ""),
                   "from_version_id": plan["live_version"]["version_id"],
                   "from_version_name": plan["live_version"]["name"],
                   "new_version_id": str(version.get("containerVersionId") or ""),
                   "new_version_name": version.get("name", ""),
                   "removed": removed, "restored": plan["restore"],
                   "publish_row_id": plan.get("publish_row_id")},
                  {"live_version": version.get("name", "")})
    log_step(AGENT_NAME, "revert_conversion",
             f"client {client_id}: {plan['method']} → live '{version.get('name', '')}' ({len(removed)} removed)")
    return {"success": True, "method": plan["method"], "removed": removed, "restored": plan["restore"],
            "live_version": version.get("name", ""),
            "live_version_id": str(version.get("containerVersionId") or "")}


def gtm_history(client_id: int, limit: int = 30) -> list:
    """Every publish, undo and card bypass for this client, newest first —
    the admin's read-only history (no token, no tag body)."""
    rows = []
    for kind in GTM_HISTORY_TYPES:
        rows += _activity_rows(client_id, kind, limit)
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    out = []
    for r in rows[:limit]:
        d = r.get("details") or {}
        out.append({"id": r.get("id"), "type": r.get("action_type"), "at": r.get("created_at"),
                    "via": d.get("via", ""), "container_path": d.get("container_path", ""),
                    "container_public_id": d.get("container_public_id", ""),
                    "container_name": d.get("container_name", ""),
                    "types": d.get("types") or [], "method": d.get("method", ""),
                    "operation": d.get("operation", "publish" if r.get("action_type") != "gtm_conversion_reverted"
                                       else "revert"),
                    "previous_version_id": d.get("previous_version_id", d.get("from_version_id", "")),
                    "previous_version_name": d.get("previous_version_name", d.get("from_version_name", "")),
                    "new_version_id": d.get("new_version_id", ""),
                    "new_version_name": d.get("new_version_name", (r.get("result") or {}).get("live_version", "")),
                    "entities": [{"kind": e.get("kind"), "name": e.get("name"), "action": e.get("action", "")}
                                 for e in (d.get("entities") or d.get("removed") or [])
                                 if isinstance(e, dict)][:40]})
    return out


def gtm_live_review(client_id: int) -> dict:
    """Admin, READ-ONLY: what is live now that is NOT ours — existing store
    purchase tags (left untouched) and tags that look unfinished (placeholder
    or date-like G- ids: "not created by the platform / needs review").
    Every entity this system writes is named "uallak — ...", so nothing
    listed here was made by us."""
    from core import gtm_service as gtm
    conn = _gtm_connection(client_id)
    if not conn.get("access_token"):
        return {"connected": False}
    try:
        live = gtm.get_live_version(conn["access_token"], conn["account_id"])
    except Exception as e:
        return {"connected": True, "error": type(e).__name__}
    return {"connected": True, "version_id": str(live.get("containerVersionId") or ""),
            "version_name": str(live.get("name") or ""),
            "ours": gtm.ours_in(live), "existing_purchase_tags": gtm.existing_purchase_tags(live),
            "needs_review": gtm.tags_needing_review(live)}


def gtm_rollback_point(client_id: int) -> dict:
    """The last publish row for the CURRENT container: its version and the
    version saved before it ({} when none)."""
    conn = _gtm_connection(client_id)
    path = conn.get("account_id") or ""
    for r in _activity_rows(client_id, "website_conversion_configured"):
        d = r.get("details") or {}
        if d.get("container_path") == path and d.get("new_version_id"):
            return {"at": r.get("created_at"), "new_version_id": d.get("new_version_id"),
                    "new_version_name": d.get("new_version_name", ""),
                    "previous_version_id": d.get("previous_version_id", ""),
                    "previous_version_name": d.get("previous_version_name", ""), "via": d.get("via", "")}
    return {}


def _tracking_snippet(gtm_container_id: str = "", ga4_measurement_id: str = "",
                      meta_pixel_id: str = "") -> str:
    """The combined HTML the widget will carry. GTM-first: when a container
    id is given, ONLY the GTM snippet goes in (GA4/pixel belong inside the
    container — double-installing them here would double-count every event)."""
    if gtm_container_id:
        return (
            f"<script>(function(w,d,s,l,i){{w[l]=w[l]||[];w[l].push({{'gtm.start':new Date().getTime(),"
            f"event:'gtm.js'}});var f=d.getElementsByTagName(s)[0],j=d.createElement(s),dl=l!='dataLayer'?"
            f"'&l='+l:'';j.async=true;j.src='https://www.googletagmanager.com/gtm.js?id='+i+dl;"
            f"f.parentNode.insertBefore(j,f);}})(window,document,'script','dataLayer','{gtm_container_id}');</script>"
            f"<noscript><iframe src=\"https://www.googletagmanager.com/ns.html?id={gtm_container_id}\" "
            f"height=\"0\" width=\"0\" style=\"display:none;visibility:hidden\"></iframe></noscript>")
    parts = []
    if ga4_measurement_id:
        parts.append(
            f"<script async src=\"https://www.googletagmanager.com/gtag/js?id={ga4_measurement_id}\"></script>"
            f"<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}"
            f"gtag('js',new Date());gtag('config','{ga4_measurement_id}');</script>")
    if meta_pixel_id:
        parts.append(
            f"<script>!function(f,b,e,v,n,t,s){{if(f.fbq)return;n=f.fbq=function(){{n.callMethod?"
            f"n.callMethod.apply(n,arguments):n.queue.push(arguments)}};if(!f._fbq)f._fbq=n;"
            f"n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;"
            f"t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}}(window,"
            f"document,'script','https://connect.facebook.net/en_US/fbevents.js');"
            f"fbq('init','{meta_pixel_id}');fbq('track','PageView');</script>"
            f"<noscript><img height=\"1\" width=\"1\" style=\"display:none\" "
            f"src=\"https://www.facebook.com/tr?id={meta_pixel_id}&ev=PageView&noscript=1\"/></noscript>")
    return "".join(parts)


def install_tracking_tags(client_id: int, gtm_container_id: str = "",
                          ga4_measurement_id: str = "", meta_pixel_id: str = "") -> dict:
    """Inject tracking tags onto a managed site via a Custom HTML widget
    (core wp/v2/widgets, WP 5.8+) — the one injection path core REST actually
    offers (no options API for third-party snippet plugins, no theme-file
    writes). Admin-triggered with explicit IDs; never runs from a standing
    scan (a scan can't know the client's container/property/pixel ids).

    GTM-first: pass gtm_container_id alone whenever possible; direct
    ga4/pixel ids are the fallback. Real limitations, checked here:
    - The site's WP user must have `unfiltered_html` (single-site admins do;
      Editors get <script> silently stripped) — so the result is VERIFIED by
      re-fetching the homepage, never assumed from a 2xx.
    - Block (FSE) themes may register no widget areas — reported as failure
      with the manual path named, not worked around blindly.
    - Widget renders where the sidebar renders (usually footer): fine for
      GTM/GA4/pixel function; not the <head> placement docs prefer."""
    ids_given = [i for i in (gtm_container_id, ga4_measurement_id, meta_pixel_id) if i]
    if not ids_given:
        return {"success": False, "errors": ["pass at least one of gtm_container_id / "
                                             "ga4_measurement_id / meta_pixel_id"]}
    if gtm_container_id and (ga4_measurement_id or meta_pixel_id):
        return {"success": False, "errors": [
            "pass EITHER gtm_container_id OR direct ids, not both — GA4/pixel belong "
            "inside the GTM container; installing them twice double-counts every event"]}

    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "errors": ["no connected website"]}
    site_url, username, app_password = _creds(connection)

    log_step(AGENT_NAME, "install_tracking_tags", f"client {client_id}: {ids_given}")
    try:
        existing = _detect_tracking_tags(wp.fetch_homepage_html(site_url))
        if gtm_container_id and existing["gtm_container_id"]:
            return {"success": False, "errors": [
                f"site already has GTM container {existing['gtm_container_id']} — "
                "configure inside it instead of installing a second container"]}

        sidebars = [s for s in wp.list_sidebars(site_url, username, app_password)
                    if s.get("id") and s.get("id") != "wp_inactive_widgets"]
        if not sidebars:
            return {"success": False, "errors": [
                "theme registers no widget areas (likely a block/FSE theme) — no core-REST "
                "injection path; install the snippet manually in wp-admin (Appearance → "
                "Editor, or a header plugin) for this site"]}

        snippet = _tracking_snippet(gtm_container_id, ga4_measurement_id, meta_pixel_id)
        widget = wp.add_custom_html_widget(site_url, username, app_password,
                                           sidebars[0]["id"], snippet,
                                           title=TRACKING_WIDGET_TITLE)

        # Verify for real: unfiltered_html stripping and non-rendering sidebars
        # both pass the POST but leave the page untagged
        after = _detect_tracking_tags(wp.fetch_homepage_html(site_url))
        verified = ((not gtm_container_id or after["gtm_container_id"] == gtm_container_id)
                    and (not ga4_measurement_id or after["ga4_measurement_id"] == ga4_measurement_id)
                    and (not meta_pixel_id or after["meta_pixel_id"] == meta_pixel_id))
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: tracking-tag install failed on "
                                 f"{site_url}: {e}"])
        return {"success": False, "errors": [str(e)]}

    _log_activity(client_id, "website_tracking_installed",
                  {"gtm": gtm_container_id, "ga4": ga4_measurement_id,
                   "pixel": meta_pixel_id, "sidebar": sidebars[0]["id"],
                   "widget_id": widget.get("id"), "verified_on_homepage": verified})
    if not verified:
        agent_alert(AGENT_NAME, [
            f"client {client_id}: tracking widget created on {site_url} but the tag does "
            "NOT render on the homepage — likely <script> stripped (WP user lacks "
            "unfiltered_html) or the sidebar doesn't render on the front page. "
            "Needs a manual look in wp-admin."])
    return {"success": True, "verified_on_homepage": verified,
            "widget_id": widget.get("id"), "sidebar": sidebars[0]["id"]}


# ─── Lead capture: wiring the client's contact form to client_leads ──────────
# Why this exists: `POST /api/leads/capture/{token}` (core/client_leads.py) was
# built with a paste-it-yourself HTML snippet as its only install path, which
# is not a real install path for a non-technical SMB owner — it left the
# client's leads section permanently empty. Since we BUILD the site, the form
# is ours to wire; the client never sees the token or the markup.
#
# Mechanism decision (checked, not assumed): this codebase installs NO contact
# form plugin — nothing anywhere creates, edits or reads a form, and
# run_standards_check only ever asserted that a page matching REQUIRED_PAGES
# ["contact"] EXISTS. So there is no plugin webhook to hook into; a plugin
# would also cost one of MAX_ACTIVE_PLUGINS and a wordpress.org dependency.
# The capture endpoint was deliberately written to accept a classic
# urlencoded `<form method="post">` (it hand-parses the body precisely so no
# JS and no python-multipart are needed), so a plain HTML form injected into
# the contact page's content via the Phase-1 REST path is the smallest thing
# that works: zero plugins, zero JS, zero cost, and GTM's built-in Form
# Submission trigger (see configure_lead_conversion) fires on it — which an
# AJAX-submitting form builder would NOT do.

LEAD_FORM_START = "<!-- uallak-lead-capture:start -->"
LEAD_FORM_END = "<!-- uallak-lead-capture:end -->"
LEAD_CAPTURE_PATH = "/api/leads/capture/"
# Marker-delimited so a re-install REPLACES the block instead of appending a
# second form (re-provision, token change, or a repeated populate run).
_LEAD_FORM_BLOCK_RE = re.compile(
    re.escape(LEAD_FORM_START) + r".*?" + re.escape(LEAD_FORM_END),
    re.S)

THANKS_PAGE_SLUG = "toda"
THANKS_PAGE_TITLE = "תודה"


def _capture_url(client_id: int) -> str:
    """This client's OWN capture endpoint. Derived per client from the HMAC
    token (core/session.create_lead_capture_token) on every call — there is no
    stored, shared or hardcoded token anywhere, and a token minted for client A
    verifies as nothing but client A."""
    from core.session import create_lead_capture_token
    base = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")
    return f"{base}{LEAD_CAPTURE_PATH}{create_lead_capture_token(client_id)}"


# FIRST-TOUCH attribution, and why it needs script here when the landing pages
# manage without any.
#
# A landing page is rendered by US, so its route reads the query string and
# writes hidden fields server-side (core/landing_pages). A WordPress page is
# rendered by WORDPRESS — we only inject content into it, so the query string
# is reachable only from the browser.
#
# It also has to be FIRST-TOUCH rather than current-URL: on a real multi-page
# site the visitor lands on the homepage with ?gclid=... and then navigates to
# צור קשר, by which point the parameters are long gone. Reading location.search
# on the contact page would therefore capture almost nothing. sessionStorage
# holds what was seen on the way in, for this browsing session only — no
# cookie, no cross-site identifier, nothing that outlives the tab.
#
# DEGRADATION IS DELIBERATE: <script> in post content survives wp_kses only for
# a user with `unfiltered_html` (single-site admins — which our provisioned
# sites use — yes; an Editor on a client's own site, no). If it is stripped,
# the FORM still works and the lead is still captured; only attribution is
# absent, and `classify_source` then honestly reports confidence "none" rather
# than guessing. That is why the fields are CREATED by the script rather than
# pre-rendered empty: absent beats a row full of empty strings pretending to be
# measured data.
_ATTRIBUTION_SCRIPT = """<script>
(function () {
  var FIELDS = ["utm_source","utm_medium","utm_campaign","utm_content","utm_term",
                "gclid","gbraid","wbraid","fbclid","ttclid","msclkid"];
  var KEY = "uallak_attr", store = {};
  try { store = JSON.parse(sessionStorage.getItem(KEY) || "{}"); } catch (e) {}
  var qs = new URLSearchParams(window.location.search), sawParams = false;
  FIELDS.forEach(function (f) {
    var v = qs.get(f);
    if (v) { store[f] = String(v).slice(0, 500); sawParams = true; }
  });
  // First touch wins: only stamp the entry page/referrer when nothing is stored
  if (!store.landing_path && (sawParams || !sessionStorage.getItem(KEY))) {
    store.landing_path = window.location.pathname.slice(0, 500);
    if (document.referrer) store.referrer = document.referrer.slice(0, 500);
  }
  try { sessionStorage.setItem(KEY, JSON.stringify(store)); } catch (e) {}
  var form = document.querySelector('form[action*="/api/leads/capture/"]');
  if (!form) return;
  Object.keys(store).forEach(function (k) {
    if (!store[k]) return;
    var input = document.createElement("input");
    input.type = "hidden"; input.name = k; input.value = store[k];
    form.appendChild(input);
  });
})();
</script>"""


def _lead_form_html(capture_url: str, thanks_url: str = "") -> str:
    """The injected block. Written to pass content_quality_issues unaided:
    starts at <h2>, every field carries a <label for=...>, no <img>, and the
    hidden/submit controls the gate skips are the only unlabelled ones."""
    redirect_field = (f'\n<input type="hidden" name="redirect" value="{thanks_url}">'
                      if thanks_url else "")
    return (
        f'{LEAD_FORM_START}\n'
        f'<div class="uallak-lead-capture">\n'
        f'<h2>השאירו פרטים ונחזור אליכם</h2>\n'
        f'<form action="{capture_url}" method="post">\n'
        f'<p><label for="uallak-lead-name">שם</label><br>\n'
        f'<input id="uallak-lead-name" name="name" type="text" autocomplete="name" required></p>\n'
        f'<p><label for="uallak-lead-phone">טלפון</label><br>\n'
        f'<input id="uallak-lead-phone" name="phone" type="tel" autocomplete="tel"></p>\n'
        f'<p><label for="uallak-lead-email">אימייל</label><br>\n'
        f'<input id="uallak-lead-email" name="email" type="email" autocomplete="email"></p>\n'
        f'<p><label for="uallak-lead-message">במה נוכל לעזור?</label><br>\n'
        f'<textarea id="uallak-lead-message" name="message" rows="4"></textarea></p>'
        f'{redirect_field}\n'
        f'<p><button type="submit">שליחה</button></p>\n'
        f'</form>\n</div>\n'
        f'{_ATTRIBUTION_SCRIPT}\n'
        f'{LEAD_FORM_END}')


def _find_contact_page(pages: list) -> dict:
    """The page the form belongs on, matched with REQUIRED_PAGES["contact"] —
    the same keyword list the standards check already uses, so 'which page is
    the contact page' has one definition in this file, not two. Published
    pages win over drafts (a draft is not where a customer lands); newest
    modified breaks a remaining tie."""
    keywords = REQUIRED_PAGES["contact"]
    matches = [p for p in pages
               if any(k.lower() in f"{(p.get('title') or {}).get('rendered', '')} "
                                   f"{p.get('slug', '')}".lower() for k in keywords)]
    if not matches:
        return {}
    matches.sort(key=lambda p: (p.get("status") == "publish", p.get("modified") or ""),
                 reverse=True)
    return matches[0]


def _ensure_thanks_page(client_id: int, site_url: str, username: str,
                        app_password: str) -> str:
    """A real thank-you page on the client's OWN site, returned as a URL for
    the form's `redirect` field. Not a nicety: a classic form post navigates
    the browser to whatever the endpoint returns, so without this a customer
    who fills in the form lands on `{"success":true,"stored":true}`. The
    capture endpoint only honours a redirect that is https AND on the same
    host as the referer (open-redirect guard), which a page on this site is.

    Idempotent — an existing page with our slug is reused, never duplicated."""
    existing = wp.list_content(site_url, username, app_password, "page", limit=50)
    for page in existing:
        if page.get("slug") == THANKS_PAGE_SLUG and page.get("status") == "publish":
            return page.get("link") or ""
    created = wp.create_content(site_url, username, app_password, "page", {
        "title": THANKS_PAGE_TITLE,
        "slug": THANKS_PAGE_SLUG,
        "status": "publish",  # a redirect target must be live, not a draft
        "excerpt": "תודה על פנייתכם — קיבלנו את הפרטים ונחזור אליכם בהקדם.",
        "content": ("<h2>תודה על פנייתכם!</h2>\n"
                    "<p>קיבלנו את הפרטים שלכם ונחזור אליכם בהקדם האפשרי.</p>"),
    })
    _log_activity(client_id, "website_content_created",
                  {"kind": "page", "title": THANKS_PAGE_TITLE, "status": "publish",
                   "purpose": "lead_capture_thanks"},
                  {"id": created.get("id"), "link": created.get("link", "")})
    return created.get("link") or ""


def install_lead_capture_form(client_id: int, page_id: int = 0) -> dict:
    """Wire the client's contact page to THEIR capture endpoint, automatically.
    Called on every site we provision (see provision_site / populate_site) and
    available to an admin for a site the client connected themselves.

    Idempotent: the block is marker-delimited, so a second run replaces it
    (picking up a rotated token) rather than adding a second form.

    VERIFIED, never assumed: `<form>` survives wp_kses only for a user with
    `unfiltered_html` (single-site admins — which our provisioned sites use —
    yes; an Editor on a client's own site, no), so the page is re-fetched
    anonymously afterwards and the result reports what a visitor actually
    gets. A draft contact page has no public URL and reports verified=None."""
    connection = _get_connection(client_id)
    if not connection:
        return {"success": False, "code": "ERR_NO_SITE",
                "errors": ["client has no connected website — the manual snippet "
                           "is the only path for a site we don't manage"]}
    site_url, username, app_password = _creds(connection)

    if not site_url.lower().startswith("https://"):
        # The endpoint's open-redirect guard only accepts an https target, so
        # on a plain-http site the visitor would land on raw JSON after
        # submitting. Refusing beats shipping that experience to a customer.
        return {"success": False, "code": "ERR_SITE_NOT_HTTPS",
                "errors": [f"{site_url} is not served over https — the post-submit "
                           "redirect back to the site cannot be used, so a customer "
                           "would land on a raw JSON response. Fix SSL first."]}

    log_step(AGENT_NAME, "install_lead_capture_form", f"client {client_id}: {site_url}")
    try:
        pages = wp.list_content(site_url, username, app_password, "page", limit=50)
        if page_id:
            page = next((p for p in pages if p.get("id") == page_id), {})
            if not page:
                return {"success": False, "code": "ERR_PAGE_NOT_FOUND",
                        "errors": [f"page {page_id} not found on {site_url}"]}
        else:
            page = _find_contact_page(pages)
        if not page:
            # Deliberately NOT auto-created: run_standards_check's rule is that
            # missing pages are reported, never conjured empty.
            return {"success": False, "code": "ERR_NO_CONTACT_PAGE",
                    "errors": [f"no contact page found on {site_url} (looked for "
                               f"{', '.join(REQUIRED_PAGES['contact'][:3])}) — create it "
                               "first, then re-run"]}

        current = wp.get_content(site_url, username, app_password, "page", page["id"])
        body = (current.get("content") or {}).get("raw", "") or ""

        # The standing quality gate applies to the WHOLE page body on update.
        # Check the pre-existing half separately so a template/page that was
        # already non-compliant reports as ITS OWN problem instead of surfacing
        # as a confusing rejection of the form we just built.
        pre_existing = content_quality_issues(_LEAD_FORM_BLOCK_RE.sub("", body))
        if pre_existing:
            return {"success": False, "code": "ERR_PAGE_QUALITY",
                    "errors": [f"the contact page's existing HTML violates the standing "
                               f"quality rules, so it cannot be updated: "
                               f"{'; '.join(pre_existing)}"]}

        thanks_url = _ensure_thanks_page(client_id, site_url, username, app_password)
        capture_url = _capture_url(client_id)
        block = _lead_form_html(capture_url, thanks_url)
        merged = (_LEAD_FORM_BLOCK_RE.sub(lambda _: block, body)
                  if _LEAD_FORM_BLOCK_RE.search(body) else f"{body}\n\n{block}")
    except wp.WordPressError as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: lead-form install on {site_url} "
                                 f"failed while reading the site: {e}"])
        return {"success": False, "errors": [str(e)]}

    # Through the gated agent-level update, not wp.update_content directly —
    # the quality rules are machine-enforced on every write and this is a write.
    updated = update_content(client_id, "page", page["id"], {"content": merged})
    if not updated.get("success"):
        return {"success": False, "code": "ERR_UPDATE_FAILED",
                "errors": updated.get("errors", ["update failed"])}

    verified, link = None, updated.get("link") or page.get("link") or ""
    attribution_live = None
    if page.get("status") == "publish" and link:
        try:
            # The client's FULL url, not just the path — the token carries no
            # characters HTML-escaping would touch, so an exact match is safe
            # and proves it is THIS client's form that rendered.
            rendered = wp.fetch_public_html(link)
            verified = capture_url in rendered
            # Reported SEPARATELY from `verified` because they fail
            # independently: wp_kses strips <script> for a user without
            # unfiltered_html while leaving the form intact, so the lead still
            # gets captured with attribution silently missing. Knowing which of
            # the two happened is the difference between "no paid traffic" and
            # "we cannot see paid traffic".
            attribution_live = "uallak_attr" in rendered
        except Exception as e:
            print(f"[website_agent] lead-form verify fetch failed for {link}: {e}")
            verified = False

    _log_activity(client_id, "website_lead_form_installed",
                  {"page_id": page["id"], "page_link": link,
                   "page_status": page.get("status"), "thanks_url": thanks_url,
                   "verified_on_page": verified,
                   "attribution_script_live": attribution_live})
    if verified and attribution_live is False:
        # Not an outage — leads still arrive. But every one of them will read
        # as "source unknown", so say it out loud rather than letting the
        # dashboard quietly report no paid traffic.
        agent_alert(AGENT_NAME, [
            f"client {client_id}: lead form on {link} works, but the attribution "
            "script was STRIPPED (the WP user likely lacks unfiltered_html). Leads "
            "will be captured with NO utm/click-id data — organic vs paid will read "
            "as unknown for this client until it is installed manually."])
    if verified is False:
        agent_alert(AGENT_NAME, [
            f"client {client_id}: lead-capture form saved to {link} but the form does "
            "NOT render for a visitor — likely <form> stripped by wp_kses (the WP user "
            "lacks unfiltered_html) or the theme doesn't output page content as-is. "
            "The client's leads section will stay empty until this is fixed manually."])
    log_step(AGENT_NAME, "install_lead_capture_form",
             f"client {client_id}: page {page['id']} wired (verified={verified})")
    return {"success": True, "page_id": page["id"], "page_link": link,
            "page_status": page.get("status"), "thanks_url": thanks_url,
            "verified_on_page": verified,
            "attribution_script_live": attribution_live}


def get_lead_capture_status(client_id: int) -> dict:
    """LIVE audit: is this client's contact page actually posting to THEIR
    capture endpoint right now? Fetches the page anonymously, so it reflects
    the visitor's reality rather than our activity log. Used by the admin
    endpoint and folded into run_standards_check as report-only."""
    connection = _get_connection(client_id)
    if not connection:
        return {"connected": False, "mode": "manual", "installed": False,
                "issues": ["no website connected — leads can only arrive via the "
                           "manual snippet on a site we don't manage"]}
    site_url, username, app_password = _creds(connection)
    status = {"connected": True, "site_url": site_url, "installed": False,
              "mode": "auto" if is_provisioned_by_us(client_id) else "connected",
              "issues": []}
    try:
        page = _find_contact_page(
            wp.list_content(site_url, username, app_password, "page", limit=50))
        if not page:
            status["issues"].append("no contact page found — nothing to wire a form onto")
            return status
        status["page_id"], status["page_link"] = page["id"], page.get("link") or ""
        if page.get("status") != "publish":
            status["issues"].append(f"contact page {page['id']} is a {page.get('status')}, "
                                    "not published — a visitor cannot reach the form")
            return status
        html = wp.fetch_public_html(status["page_link"])
        # Match this client's OWN url, not just the path: a form left over from
        # another client's token would capture into the wrong account, which is
        # worth catching loudly rather than reporting as "installed".
        if _capture_url(client_id) in html:
            status["installed"] = True
        elif LEAD_CAPTURE_PATH in html:
            status["issues"].append("the contact page posts to a capture URL that is NOT "
                                    "this client's — leads are landing in another account")
        else:
            status["issues"].append("contact page has no uallak capture form — leads from "
                                    "it are not reaching the dashboard")
    except Exception as e:
        status["issues"].append(f"lead-capture check failed: {e}")
    return status


def lead_capture_summary(client_id: int) -> dict:
    """What the CLIENT's own dashboard shows, read from the activity log
    rather than the live site — this runs on a dashboard page load, and two
    HTTP round trips to the client's site is the wrong price for rendering an
    info panel. get_lead_capture_status() is the live-truth version."""
    row = (_db().table("client_activity").select("details,created_at")
           .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
           .eq("action_type", "website_lead_form_installed")
           .order("created_at", desc=True).limit(1).execute().data or [])
    details = (row[0].get("details") or {}) if row else {}
    return {
        "site_connected": is_connected(client_id),
        "managed_by_us": is_provisioned_by_us(client_id),
        # verified_on_page is None for a draft page — installed, not yet public
        "auto_wired": bool(row) and details.get("verified_on_page") is not False,
        "page_link": details.get("page_link") or "",
    }


def _extract_logo_palette(logo_bytes: bytes) -> list:
    """Dominant brand colors from a logo image: quantize small, drop
    near-white/near-black (backgrounds and outlines), return up to 3 hex
    colors by pixel share."""
    import io
    from PIL import Image
    image = Image.open(io.BytesIO(logo_bytes)).convert("RGB").resize((64, 64))
    counts = {}
    for count, rgb in image.getcolors(64 * 64):
        r, g, b = rgb
        if max(r, g, b) > 245 or max(r, g, b) < 25:  # near-white / near-black
            continue
        counts[rgb] = counts.get(rgb, 0) + count
    # Quantize similar shades together (32-step buckets) so anti-aliasing
    # doesn't fragment one brand color into dozens of entries. Each bucket
    # keeps its heaviest exact shade as the representative color.
    buckets = {}  # bucket key -> [representative rgb, rep count, bucket total]
    for (r, g, b), count in counts.items():
        key = (r // 32, g // 32, b // 32)
        bucket = buckets.setdefault(key, [(r, g, b), count, 0])
        if count > bucket[1]:
            bucket[0], bucket[1] = (r, g, b), count
        bucket[2] += count
    top = sorted(buckets.values(), key=lambda bucket: -bucket[2])[:3]
    return ["#{:02X}{:02X}{:02X}".format(*rgb) for rgb, _, _ in top]


def apply_brand_identity(client_id: int, logo_url: str = "", industry_hint: str = "") -> dict:
    """THE brand-identity step for every site build/edit — and the extension
    point future logo/media-generation agents plug into (they call this same
    function with their generated logo URL; nothing else changes).

    Logo present → analyze it (dominant colors) and that palette drives the
    site. No logo → NEVER block and NEVER ask the client design questions
    (standing rule: zero design questionnaire — industry/tone already live in
    the sales-chat data): fall back to the neutral-by-industry palette.

    v1 records the decision (activity log + return value) for content/site
    work to consume; automated theme re-skinning from the palette is the
    deferred half — see the website skill."""
    palette, source = None, ""
    if logo_url:
        try:
            palette = _extract_logo_palette(wp.fetch_bytes(logo_url))
            source = "logo"
        except Exception as e:
            log_step(AGENT_NAME, "apply_brand_identity",
                     f"client {client_id}: logo analysis failed ({e}) — using neutral palette")
    if not palette:
        key = (industry_hint or "").strip().lower()
        palette = list(NEUTRAL_PALETTES.get(key, NEUTRAL_PALETTES["default"]))
        source = f"neutral_{key or 'default'}"

    _log_activity(client_id, "website_brand_identity",
                  {"source": source, "palette": palette, "logo_url": logo_url})
    log_step(AGENT_NAME, "apply_brand_identity", f"client {client_id}: {source} {palette}")
    return {"success": True, "source": source, "palette": palette}


# ─── Competitive landscape: look at the market before building the site ──────
# Standing rule this extends: design decisions come from sales-chat data and the
# client's logo, NEVER a design questionnaire. Competitor research is a third
# input of the same kind — evidence we gather ourselves, nothing the client is
# asked to answer. It informs structure and direction; it never copies a layout.
#
# The BOTH-SIDES-OF-THE-SERP rule is the point of the exercise: businesses
# buying a search term often run newer, better-built landing pages precisely
# because they pay for the traffic, so the paid side is worth studying even when
# the advertiser is smaller than the organic incumbents. The research lens
# (core/competitor_research, "website") is told to cover both and to say so
# explicitly when the paid side wasn't observable — an unobservable ad result is
# reported, never quietly backfilled with organic ones.

SITE_BLUEPRINT_SYSTEM = """You are uallak's web strategist, turning raw competitive research
into a concrete build brief for ONE Israeli small business's WordPress site.

You receive the business context, its brand palette, and research covering competitors from
BOTH the organic and paid results for their local searches.

`existing_site_reference`, when present, is the client's CURRENT non-WordPress site — the
public title, description and headings we could see. It is the strongest signal you have
about what this business actually offers and how it talks about itself, so mine it for
services, structure and language. It is REFERENCE, NOT A SPEC: the client has been told
explicitly that this is a rebuild and the design will be new, not a copy of their old site.
Carry across what the business IS; never try to reproduce the old layout or wording.

Rules:
- INFORM, NEVER COPY: recommend structure and direction that fits the niche, never a
  reproduction of a named competitor's layout, wording or design.
- Only recommend what our stack actually builds: WordPress pages/sections, copy direction,
  imagery direction. No custom apps, no paid plugins, no theme purchases.
- Every site we build already has בית/אודות/שירותים/צור קשר/תקנון — propose what those
  should CONTAIN and what (if anything) to add, not a from-scratch sitemap.
- Never invent metrics. If the research did not observe something, say so.
- HARD LIMITS: max 6 page_recommendations, max 5 design_directions, max 4
  conversion_recommendations, max 3 differentiators; every string max 1 sentence.

Return JSON only:
{"page_recommendations": [{"page": "Hebrew page name", "should_contain": "English, 1 sentence"}],
 "design_directions": ["English, 1 sentence each"],
 "conversion_recommendations": ["English, 1 sentence each"],
 "differentiators": ["English, 1 sentence each — what this site does that competitors don't"],
 "notes_for_johnny": "English, max 3 sentences, including anything the research could NOT see"}"""


def research_site_landscape(client_id: int, force_refresh: bool = False) -> dict:
    """Competitor research → a concrete site build brief, recorded for the
    human and for whatever populates the site later.

    Two-stage on purpose (the house pattern support_agent already uses): a
    web-search TEXT call gathers the landscape, then a JSON call turns it into
    a structured brief — search citations split a response into multiple text
    blocks and do not mix with strict single-object JSON output.

    Deliberately does NOT edit the site. v1 records the brief; acting on it is
    a human's call (or a future content generator's input), exactly like
    apply_brand_identity records a palette without re-skinning the theme."""
    from core import competitor_research

    research = competitor_research.research(client_id, "website",
                                            force_refresh=force_refresh)
    if not research.get("success"):
        return {"success": False, "errors": [f"landscape research unavailable: "
                                             f"{research.get('error', 'unknown')}"]}

    try:
        payload = {
            "business": _business_context_for_research(client_id),
            "brand_palette": _latest_palette(client_id),
            "competitor_research": research["summary"],
        }
        # The client's own previous site, when they came in through the rebuild
        # path. Empty for a client who never had one — the normal case.
        reference = _rebuild_reference(client_id)
        if reference:
            payload["existing_site_reference"] = reference
        blueprint = timed_step(
            AGENT_NAME, "site_blueprint_llm",
            lambda: safe_claude_json_call(SITE_BLUEPRINT_SYSTEM,
                                          json.dumps(payload, ensure_ascii=False),
                                          max_tokens=1600, client_id=client_id,
                                          cost_category="claude_website_research"))
    except Exception as e:  # includes ClaudeJSONError and a missing/odd client row
        agent_alert(AGENT_NAME, [f"client {client_id}: site blueprint build failed: {e}"])
        return {"success": False, "errors": [str(e)]}

    _log_activity(client_id, "website_landscape_researched",
                  {"blueprint": blueprint, "research_cached": research.get("cached", False),
                   "tool_grounded": bool(research.get("tool_competitors"))},
                  {"research_summary": research["summary"][:2000]})
    log_step(AGENT_NAME, "research_site_landscape",
             f"client {client_id}: {len(blueprint.get('page_recommendations') or [])} page recs")
    return {"success": True, "blueprint": blueprint,
            "research_summary": research["summary"],
            "research_cached": research.get("cached", False)}


def _business_context_for_research(client_id: int) -> dict:
    """seo_agent's context builder, reused rather than reimplemented (same
    reason media_agent reuses it) — minus the raw chat transcript, which a
    structure/design brief has no use for."""
    from agents.seo_agent import _business_context
    context = _business_context(client_id)
    context.pop("sales_chat_answers", None)
    return context


def _latest_palette(client_id: int) -> list:
    rows = (_db().table("client_activity").select("details")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", "website_brand_identity")
            .order("created_at", desc=True).limit(1).execute().data or [])
    return ((rows[0].get("details") or {}).get("palette") or []) if rows else []


def get_site_blueprint(client_id: int) -> dict:
    """The most recent recorded build brief, for whoever populates or reworks
    the site. Read-only and free — never triggers new research."""
    rows = (_db().table("client_activity").select("details,created_at")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", "website_landscape_researched")
            .order("created_at", desc=True).limit(1).execute().data or [])
    if not rows:
        return {"exists": False, "blueprint": {}}
    return {"exists": True, "blueprint": (rows[0].get("details") or {}).get("blueprint") or {},
            "researched_at": rows[0].get("created_at", "")}


# ─── Phase 2: provision a NEW site (InstaWP, admin-triggered only) ────────────

def provision_site(client_id: int, site_name: str = "",
                   logo_url: str = "", industry_hint: str = "",
                   triggered_by: str = "admin") -> dict:
    """Spin up a real WordPress site for a client who has none: clone the
    uallak master template on InstaWP (reserved = billable — the hosting cost
    passthrough in PRICING exists because of this call), then rotate the
    template's baked-in Application Password for a per-site one and store the
    connection exactly like a Phase-1 connect. From that point every Phase-1
    tool (publish/update/SEO) works on the new site unchanged.

    `triggered_by` ('admin' | 'client') is recorded on the activity row only
    — an audit trail of who actually pulled the billable trigger, since
    request_self_provision() is now a second caller of this same function
    (see its docstring for why client-facing provisioning is safe here)."""
    from core import instawp_service as iwp

    template_slug = os.environ.get("WEBSITE_TEMPLATE_SLUG", "")
    template_user = os.environ.get("WEBSITE_TEMPLATE_WP_USERNAME", "uallak")
    template_app_password = os.environ.get("WEBSITE_TEMPLATE_APP_PASSWORD", "")
    if not template_slug or not template_app_password:
        return {"success": False,
                "errors": ["WEBSITE_TEMPLATE_SLUG / WEBSITE_TEMPLATE_APP_PASSWORD not configured "
                           "— create the master template on InstaWP first (see website skill)"]}
    if is_connected(client_id):
        # Provisioning would orphan a paid site or clobber a live connection —
        # disconnect deliberately first if a rebuild is really wanted
        return {"success": False, "errors": ["client already has a connected website"]}

    log_step(AGENT_NAME, "provision_site", f"client {client_id} ({site_name or 'auto-named'})")
    site = {}
    try:
        site = timed_step(
            AGENT_NAME, "provision_create",
            lambda: iwp.create_site_from_template(template_slug, site_name))
        if site.get("task_id") and not site.get("is_pool"):
            timed_step(AGENT_NAME, "provision_wait",
                       lambda: iwp.wait_until_ready(site["task_id"]))
        site_url = wp.normalize_site_url(site["wp_url"])

        # Rotate: every clone inherits the template's shared Application
        # Password — mint a per-site one, store it, then revoke everything else
        minted = wp.create_application_password(
            site_url, template_user, template_app_password,
            name=f"uallak-client-{client_id}")
        per_site_password = minted["password"]
        for existing in wp.list_application_passwords(site_url, template_user,
                                                      per_site_password):
            if existing.get("uuid") != minted.get("uuid"):
                wp.delete_application_password(site_url, template_user,
                                               per_site_password, existing["uuid"])
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: provisioning failed: {e}"])
        # A reserved site bills until deleted — don't leave a half-provisioned orphan
        if site.get("id"):
            try:
                iwp.delete_site(site["id"])
            except Exception as cleanup_error:
                agent_alert(AGENT_NAME,
                            [f"client {client_id}: cleanup of InstaWP site "
                             f"{site['id']} ALSO failed ({cleanup_error}) — delete it "
                             "manually in the InstaWP dashboard or it keeps billing"])
        # A self-service request has no admin watching the alert channel in
        # real time — this is the client-facing progress signal (see
        # _provision_state_from_activity) that tells them (and a page reload)
        # it's dead rather than still running.
        _log_activity(client_id, "website_provision_failed",
                      {"error": str(e), "triggered_by": triggered_by})
        return {"success": False, "errors": [str(e)]}

    from agents.client_agent import upsert_account
    upsert_account(client_id, WORDPRESS_PLATFORM, site_url,
                   f"{template_user}:{per_site_password}", "active")
    _overview_cache.pop(client_id, None)
    _log_activity(client_id, "website_provisioned",
                  {"site_url": site_url, "provider": "instawp",
                   "site_id": site.get("id"), "triggered_by": triggered_by})
    log_step(AGENT_NAME, "provision_site", f"client {client_id}: live at {site_url}")

    # Standing rules kick in immediately on every new site: plugins + page
    # structure (verifies the template kept its shape) and brand identity
    # (logo analysis or the neutral-by-industry fallback). Both are
    # best-effort here — the site IS provisioned; problems alert, not abort.
    result = {"success": True, "site_url": site_url, "site_id": site.get("id")}

    # Lead capture is wired HERE, at build time, on every site we create — the
    # client never sees a token or an embed snippet. BEFORE the standards check
    # on purpose: that check now reports an unwired contact form as an issue,
    # and alerting about a gap we are two lines away from closing is noise.
    # Its own try, because a failure here must not mask a successful provision
    # (the site is live either way) and the function already alerts on the
    # paths that matter.
    try:
        result["lead_capture"] = install_lead_capture_form(client_id)
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: lead-capture wiring failed on "
                                 f"{site_url}: {e} — the site is live but its contact "
                                 "form is not feeding client_leads"])
        result["lead_capture"] = {"success": False, "errors": [str(e)]}

    try:
        result["standards"] = run_standards_check(client_id)
        result["brand"] = apply_brand_identity(client_id, logo_url, industry_hint)
    except Exception as e:
        agent_alert(AGENT_NAME, [f"client {client_id}: post-provision standards/brand "
                                 f"step failed on {site_url}: {e}"])

    # Look at the competitive landscape for every site we build. Its own try
    # and LAST because it is the only step here that costs a web-search fee and
    # the only one that changes nothing on the site — a failure must not touch
    # the provision result. The brief is recorded for the human and for
    # whatever populates the site later (get_site_blueprint).
    try:
        result["landscape"] = research_site_landscape(client_id)
    except Exception as e:
        log_step(AGENT_NAME, "provision_site",
                 f"client {client_id}: landscape research failed ({e}) — site is fine, "
                 "brief can be built later via POST /api/website/research-landscape")
        result["landscape"] = {"success": False, "errors": [str(e)]}
    return result


# ─── Self-service entry point (client dashboard, "Create a new site for me") ─

def _provision_state_from_activity(activity: list) -> str | None:
    """'requested' (background task still running) | 'failed' | None, read
    from an already-fetched client_activity list (newest first) — the
    client-facing progress signal for a self-service request. 'connected' is
    NOT reported here; callers check client_accounts/is_connected for that,
    same as every other platform card.

    Stops at the FIRST of the three provisioning milestones (requested /
    failed / provisioned) — not just the first requested/failed — so a long-
    since-succeeded request (site since disconnected, client trying again)
    doesn't get misread as still in progress just because that old
    'requested' row is still further back in the same history."""
    for entry in activity:
        if entry.get("agent_name") != AGENT_NAME:
            continue
        action = entry.get("action_type")
        if action == "website_provision_requested":
            return "requested"
        if action == "website_provision_failed":
            return "failed"
        if action == "website_provisioned":
            return None
    return None


def _package_includes_hosting(client_id: int) -> bool:
    """True ONLY when we can positively confirm the client's ORIGINAL
    checkout package included the new-site hosting line — the literal
    monthly_breakdown key PRICING['website']['new_site_hosting']['label_he']
    the onboarding prompt is instructed to write whenever a package builds a
    NEW site (see onboarding_agent's BUDGET PYRAMID #5, point 5). Fails
    CLOSED: any gap in the lookup (no checkout activity, no matching lead/
    proposal, package_id absent from the stored proposal, key not present)
    returns False. Self-provisioning a real recurring InstaWP cost is the
    wrong place to assume an entitlement that's never actually verified
    anywhere else in the codebase (see the website skill's "Self-service
    provisioning" section) — no proposal match is a reason to say no, not a
    reason to guess yes.

    Package UPGRADES (get_upgrade_tiers) never add website hosting — an
    upgrade's subscription_created row has no package_id/monthly_breakdown
    to check at all, so this only ever looks at the ORIGINAL checkout row.

    The lookup itself is client_journey._chosen_package - one answer to "which
    package did they buy", which also covers an admin-created billing-exempt
    account's explicit grant (core/client_auth.exempt_package)."""
    from agents.onboarding_agent import PRICING
    from core.client_journey import _chosen_package
    hosting_label = PRICING["website"]["new_site_hosting"]["label_he"]
    chosen = _chosen_package(client_id)
    if not chosen:
        return False
    return hosting_label in (chosen.get("monthly_breakdown") or {})


def request_self_provision(client_id: int, background_tasks=None) -> dict:
    """The ONLY client-facing trigger for provision_site — the dashboard's
    "הקימו לי אתר" button, deliberately narrower than the admin endpoint (no
    site_name/logo_url/industry_hint params a client could fumble; business
    info is already on file from onboarding and the neutral-palette fallback
    needs none of it — see apply_brand_identity). Money starts moving the
    instant InstaWP's is_reserved:true call succeeds, same as the admin path;
    the safety net here is procedural AND now a real entitlement check
    (_package_includes_hosting) — not a missing-data gate: one click, one
    immediate confirmation, and the checks below make both a duplicate site
    and an unbilled one genuinely impossible to trigger by accident.

    Runs in the background (`background_tasks`, duck-typed exactly like
    engagement_agent's `_dispatch_approved` — this module stays fastapi-free)
    since provisioning genuinely takes real minutes (InstaWP clone + task
    poll + credential rotation + standards/brand pass) and must never block
    the client's click.

    Returns a `code` field (matching the `{"code": "ERR_X"}` server
    error-code pattern — see the i18n skill) on every failure branch, so the
    calling endpoint can raise a properly localizable HTTPException instead
    of leaking raw English strings past the client's chosen UI language."""
    if is_connected(client_id):
        return {"success": False, "code": "ERR_WEBSITE_ALREADY_CONNECTED",
                "errors": ["client already has a connected website"]}
    if not _package_includes_hosting(client_id):
        return {"success": False, "code": "ERR_WEBSITE_NOT_IN_PACKAGE",
                "errors": ["client's package does not include new-site hosting"]}
    recent = (_db().table("client_activity").select("agent_name,action_type")
              .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
              .order("created_at", desc=True).limit(5).execute().data or [])
    if _provision_state_from_activity(recent) == "requested":
        return {"success": False, "code": "ERR_WEBSITE_PROVISION_IN_PROGRESS",
                "errors": ["a provisioning request is already in progress"]}
    if background_tasks is None:
        return {"success": False,
                "errors": ["self-provisioning unavailable in this context"]}

    from agents.client_agent import get_client, log_communication
    client = get_client(client_id)
    _log_activity(client_id, "website_provision_requested", {"triggered_by": "client"})
    log_communication(client_id, "outbound", "dashboard_chat",
                      'קיבלנו! מקימים לכם עכשיו אתר וורדפרס חדש — ההקמה וההגדרה '
                      'הראשונית לוקחות בדרך כלל כמה דקות. נעדכן כאן ברגע שהוא מוכן. 🚀')
    background_tasks.add_task(_run_self_provision, client_id, client.get("name", ""))
    return {"success": True, "status": "requested"}


def _run_self_provision(client_id: int, business_name: str):
    """Background worker for request_self_provision(). No logo_url/
    industry_hint on purpose — the neutral-by-industry default palette IS
    the intended v1 result for a self-service build, same as it would be for
    an admin-triggered one run without extra input."""
    from agents.client_agent import log_communication
    result = provision_site(client_id, site_name=business_name, triggered_by="client")
    if result.get("success"):
        log_communication(client_id, "outbound", "dashboard_chat",
                          f'האתר החדש שלכם מוכן! 🎉\n{result["site_url"]}\n'
                          'זה מבוסס על תבנית מקצועית עם עיצוב נקי כברירת מחדל — '
                          'נדבר בהמשך על מיתוג, תוכן ומאמרים לאתר.')
    else:
        log_communication(client_id, "outbound", "dashboard_chat",
                          'משהו השתבש בהקמת האתר החדש. הצוות שלנו כבר קיבל התראה '
                          'ויחזור אליכם בהקדם — אין צורך לנסות שוב בינתיים.')


def populate_site(client_id: int, items: list) -> dict:
    """Fill a (freshly provisioned) site with the setup package's initial
    content — pages and the initial article batch. Items are ALREADY-GENERATED
    publish specs (same shape publish_content takes); this just pipes them
    through Phase 1, so drafts-by-default and per-item alerting apply as-is."""
    log_step(AGENT_NAME, "populate_site", f"client {client_id}: {len(items)} items")
    summary = {"success": True, "created": [], "failed": 0, "errors": []}
    for item in items:
        result = publish_content(client_id, item)
        if result.get("success"):
            summary["created"].append({"id": result["id"], "kind": result["kind"],
                                       "status": result["status"]})
        else:
            summary["failed"] += 1
            summary["errors"].append({"title": (item or {}).get("title", ""),
                                      "errors": result.get("errors", [])})
    if summary["failed"]:
        summary["success"] = False

    # Re-assert the lead form on sites we built: a populate run can introduce
    # the REAL contact page (the template's placeholder is what provision-time
    # wiring landed on), and the marker-delimited block makes a re-run a
    # replace, not a duplicate. Only for our own sites — never silently edit a
    # page on a site the client connected themselves.
    if is_provisioned_by_us(client_id):
        try:
            summary["lead_capture"] = install_lead_capture_form(client_id)
        except Exception as e:
            summary["lead_capture"] = {"success": False, "errors": [str(e)]}

    _log_activity(client_id, "website_populated",
                  {"requested": len(items), "created": len(summary["created"]),
                   "failed": summary["failed"]})
    log_step(AGENT_NAME, "populate_site",
             f"client {client_id}: {len(summary['created'])} created, "
             f"{summary['failed']} failed")
    return summary


# ─── Daily health scan ────────────────────────────────────────────────────────

def _issue_already_alerted(client_id: int, issue_key: str) -> bool:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=ISSUE_DEDUP_DAYS)).isoformat()
    result = (
        _db().table("client_activity")
        .select("id")
        .eq("client_id", client_id)
        .eq("agent_name", AGENT_NAME)
        .eq("action_type", "website_issue_detected")
        .eq("details->>issue_key", issue_key)
        .gte("created_at", cutoff)
        .limit(1)
        .execute()
    )
    return bool(result.data)


def run_health_scan() -> dict:
    """Daily: verify every connected site is reachable and the stored
    Application Password still works (they're revocable in wp-admin). Alerts
    with the same dedup idea as the ads scans."""
    log_step(AGENT_NAME, "health_scan", "starting")
    rows = (
        _db().table("client_accounts").select("*")
        .eq("platform", WORDPRESS_PLATFORM).eq("status", "active")
        .execute().data or []
    )
    summary = {"sites_scanned": 0, "issues": 0}
    for raw in rows:
        # Each row decrypted for ITS OWN client (the ciphertext is bound to it)
        connection = hydrate(raw)
        client_id = connection["client_id"]
        site_url, username, app_password = _creds(connection)
        summary["sites_scanned"] += 1
        issue = ""
        try:
            wp.get_current_user(site_url, username, app_password)
        except wp.WordPressError as e:
            issue = (f"credentials rejected — client must reconnect ({e})"
                     if wp.is_auth_error(e) else f"REST error: {e}")
        except Exception as e:
            issue = f"site unreachable: {e}"
        if not issue:
            continue
        summary["issues"] += 1
        issue_key = "website_auth" if "reconnect" in issue else "website_down"
        if _issue_already_alerted(client_id, issue_key):
            continue
        _log_activity(client_id, "website_issue_detected",
                      {"issue_key": issue_key, "site_url": site_url, "issue": issue})
        agent_alert(AGENT_NAME, [f"client {client_id}: {site_url}: {issue}"])
    log_step(AGENT_NAME, "health_scan",
             f"done — {summary['sites_scanned']} sites, {summary['issues']} issues")
    return summary
