"""client_state — ONE read-only snapshot of a client's account, for every agent.

Why: each agent used to see only its own slice. The website persona had no
Tag Manager read at all, so asked "is my tracking working?" it said it could
not see measurement numbers — while the Performance page card, one screen
away, knew the container, the site match and the token health. This module is
the shared answer to "what is true about this client right now", built ONLY
from the readers that already exist:

  channels ....... performance.channel_statuses (THE status resolver)
  tracking ....... gtm_connection.connection_view + website_agent.gtm_missing_scopes
                   + the website_tracking card (lead event live in the PUBLISHED version)
  connections .... client_journey.connection_status + client_agent.get_accounts
                   (rows WITHOUT secrets) + google_ads_agent.connection_info
  campaigns ...... google_ads_agent / meta_ads_agent.get_campaign_performance
  budget ......... budget_agent.get_forecast (stated) + the paid cards' 30-day spend
  leads .......... the leads card (client_leads) + crm_agent.get_status
  approvals ...... engagement_agent.get_suggestions + open agent_actions cards
  website ........ website_agent.get_site_overview
  landing_pages .. landing_page_agent.dashboard_payload
  media .......... media_agent.get_monthly_usage
  media_folder ... drive_mirror.list_folder (what is in their Drive media folder)
  package ........ client_journey.required_connections
  site_security .. php_exposure.site_security_fact (PHP2Shell: the STORED last
                   check per WordPress site — no request to the site here)
  outreach ....... outreach_tracker.for_agent
  creative_tools . vendor_tools.statuses (each tool on its own, no key, no last4)
                   + avatar_video.providers_view
  voice .......... voice_recordings.for_agent (the Drive voice folder listing)
  store .......... store_agent.section (the online store, READ-ONLY: 30-day
                   aggregates only, no customer data)

Rules:
- Read-only. Nothing here writes to a platform; no new platform call exists
  here — every one below is a reader the dashboard already makes, behind its
  own cache, and each section is cached again here (SECTION_TTL) so a chat
  turn costs nothing extra while the snapshot is fresh.
- Failures are never cached and never reach a model as text: a section whose
  read raised (or came back with "error") is left out and named in
  `_failed`. support_agent maps those names to data topics and decides the
  fixed "can't pull that up" line in code (HANDOFF-chat-data-availability.md);
  the Control Room turns them into explicit data_gaps.
- A dead or half-set-up connection is NOT a failure — it is a fact the read
  returned (needs_reconnect, missing permissions, mismatch) and agents state it
  and offer the fix (core/agent_actions).
- Never a token, never a secret: get_accounts strips secrets, connection_view
  carries none, and nothing here reads a credential column.
"""
import json
import re
import time
from datetime import datetime, timezone

SERVICE_NAME = "client_state"

SECTION_TTL = {"channels": 300, "website": 300, "media_folder": 300, "website_traffic": 600,
               "store": 600,
               # plugin/theme versions move slowly and a cold read is several HTTP calls
               "site_updates": 6 * 3600}
DEFAULT_TTL = 120

# section -> the data_topic a client question about it is labelled with
SECTION_TOPIC = {
    "channels": "account", "connections": "account", "budget": "account",
    "approvals": "account", "media": "account", "media_folder": "account", "package": "account",
    "connected_folders": "account",
    "tracking": "tracking", "leads": "leads",
    "google_campaigns": "google_ads", "meta_campaigns": "meta_ads",
    "website": "website", "landing_pages": "website", "site_security": "website",
    # Its own topic: an unreadable outreach record (migration not run yet)
    # must not turn every "account" question into the can't-read line
    "outreach": "outreach",
    "creative_tools": "account",
    # Its own topic: an unreadable Drive voice folder must not turn every
    # "account" question into the can't-read line
    "voice": "voice",
    "website_traffic": "website",
    "site_updates": "website",
    # Its own topic: an unreadable store must not block website answers
    "store": "store",
}

_cache = {}   # (client_id, section) -> (time, value)


class _ReadFailed(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def forget(client_id: int):
    for key in [k for k in _cache if k[0] == client_id]:
        _cache.pop(key, None)


def _warn(message: str, **fields):
    from core.redaction import redact
    print(json.dumps({"severity": "WARNING", "message": redact(message), "service": SERVICE_NAME,
                      **fields}, ensure_ascii=False, default=str), flush=True)


def _ok(value: dict) -> dict:
    """A reader that answered with an error dict is a failed read."""
    if isinstance(value, dict) and value.get("error"):
        raise _ReadFailed(str(value["error"])[:200])
    return value


# ─── Sections (each compact: what an agent needs to answer, nothing more) ────

def _channels(client_id: int) -> dict:
    from core import performance
    statuses = performance.channel_statuses(client_id)
    by_channel = {}
    for channel, card in (statuses.get("channels") or {}).items():
        compact = {"status": card.get("status")}
        for key in ("reason", "note", "key_numbers", "period_days", "live_types"):
            if card.get(key) is not None:
                compact[key] = card[key]
        when = card.get("data_pulled_at") or card.get("last_checked")
        if when:
            compact["as_of"] = when
        by_channel[channel] = compact
    return {"package_readable": bool(statuses.get("plan_resolved")), "by_channel": by_channel}


_TOKEN_HEALTH = {"ok": "ok", "token_dead": "expired_needs_reconnect",
                 "container_unavailable": "lost_access_to_container",
                 "access_pending": "waiting_on_uallak_setup", "unavailable": "could_not_check_now"}


def _store(client_id: int) -> dict:
    """The online store (agents/store_agent): connected or not, and the last
    30 days as AGGREGATES only — never a customer's name, address, phone or
    e-mail (those are fetched only for one order on the client's explicit ask)."""
    from agents import store_agent
    from core import woocommerce_service
    try:
        view = store_agent.section(client_id)
    except woocommerce_service.StoreError as e:
        raise _ReadFailed(e.code) from None
    if view.get("readable") is False:
        raise _ReadFailed("store connection unreadable")
    return view


def _conversion_choice(client_id: int, live_types) -> dict:
    """What counts as a conversion for this client (core/conversion_types)
    and which of the Tag Manager ones are not live yet (None = unknown)."""
    from core import conversion_types
    choice = conversion_types.get(client_id)
    out = {"conversion_types": choice["types"],
           "conversion_types_he": conversion_types.labels(choice["types"]),
           "conversion_types_confirmed": choice["confirmed"],
           # False: the choice could not be read — no setup card is offered on a guess
           "conversion_types_readable": choice.get("stored", True)}
    if live_types is not None:
        out["conversion_types_not_live"] = [t for t in choice["types"]
                                            if t in conversion_types.GTM_TYPES and t not in live_types]
    return out


def _tracking(client_id: int, channels: dict) -> dict:
    from core import gtm_connection
    from agents.website_agent import gtm_missing_scopes
    view = gtm_connection.connection_view(client_id)
    if not view.get("connected"):
        return {"connected": False, **_conversion_choice(client_id, None)}
    health = _TOKEN_HEALTH.get((view.get("token") or {}).get("state", "ok"), "could_not_check_now")
    missing = bool(gtm_missing_scopes(client_id))
    card = ((channels or {}).get("by_channel") or {}).get("website_tracking") or {}
    lead_live = {"active": True, "connected_no_data": False}.get(card.get("status"))
    container = view.get("container") or {}
    site = view.get("site") or {}
    return {
        "connected": True,
        "container_name": container.get("name", ""),
        "container_id": container.get("public_id", ""),
        # what the client's homepage loads: found (with its id) | none (no
        # Tag Manager snippet) | no_site (no website connected) | unknown
        "site_snippet": {"status": site.get("status"), "container_id": site.get("gtm_id")},
        "matches_site": view.get("match"),    # match | mismatch | no_gtm_on_site | no_site | unknown
        "connection_health": health,
        "missing_permissions": missing,
        "needs_reconnect": missing or health in ("expired_needs_reconnect", "lost_access_to_container"),
        # True: a lead event is live in the PUBLISHED version; False: not set
        # up yet; None: could not be confirmed on this read
        "lead_event_live": lead_live,
        "checked_at": view.get("checked_at"),
        **_conversion_choice(client_id, card.get("live_types") if "live_types" in card else None),
    }


def _connections(client_id: int) -> dict:
    from agents.client_agent import get_accounts
    from core import client_journey
    status = client_journey.connection_status(client_id)
    accounts = get_accounts(client_id)   # never carries secrets
    out = {
        "package_readable": bool(status.get("resolved")),
        "required": status.get("expected") or [],
        "connected": status.get("connected") or [],
        "missing": status.get("missing") or [],
        # Connected but not usable yet (e.g. the AI-presenter video path is
        # still switched off): agents say `message_he` plainly and offer the
        # alternative — never "it's all set"
        "connected_not_ready": [{"step": n.get("step"), "say": n.get("message_he", "")}
                                for n in status.get("notices") or []],
        "active_platforms": sorted({a.get("platform") for a in accounts if a.get("status") == "active"}),
        "waiting_platforms": sorted({a.get("platform") for a in accounts
                                     if a.get("status") not in ("active", None, "")}),
    }
    try:
        from agents.google_ads_agent import connection_info
        info = connection_info(client_id)
        if info:
            out["google_ads_account"] = {"id": info.get("display_id", ""), "name": info.get("name", ""),
                                         "status": info.get("status", "")}
            from agents.google_ads_agent import grant_needs_reconnect
            out["google_ads_account"]["needs_reconnect"] = bool(grant_needs_reconnect(client_id))
    except Exception as e:
        _warn(f"client {client_id}: google ads connection_info failed: {type(e).__name__}",
              client_id=client_id)
    return out


def _campaigns(perf: dict) -> dict:
    if isinstance(perf, dict) and perf.get("needs_reconnect"):
        # A dead grant is a FACT the agents state (and offer the reconnect
        # card for), not a failed read behind the "can't pull that up" line
        return {"connected": True, "needs_reconnect": True}
    perf = _ok(perf)
    if not perf.get("connected"):
        return {"connected": False}
    campaigns = perf.get("campaigns") or []
    keep = ("name", "status", "impressions", "clicks", "cost", "conversions")
    by_status = {}
    for c in campaigns:
        by_status[c.get("status", "")] = by_status.get(c.get("status", ""), 0) + 1
    return {"connected": True, "window": "last_30_days", "count_by_status": by_status,
            "campaigns": [{k: c.get(k) for k in keep if k in c} for c in campaigns[:15]]}


def _google_campaigns(client_id: int) -> dict:
    from agents.google_ads_agent import get_campaign_performance
    return _campaigns(get_campaign_performance(client_id))


def _meta_campaigns(client_id: int) -> dict:
    from agents.meta_ads_agent import get_campaign_performance
    return _campaigns(get_campaign_performance(client_id))


def _budget(client_id: int, channels: dict) -> dict:
    from agents.budget_agent import get_forecast
    forecast = get_forecast(client_id)
    cards = (channels or {}).get("by_channel") or {}
    spend = {ch: (cards.get(ch) or {}).get("key_numbers", {}).get("spend")
             for ch in ("google_ads", "meta")
             if (cards.get(ch) or {}).get("status") == "active"}
    return {"stated_monthly_budget_ils": forecast.get("stated_marketing_budget_ils")
            if forecast.get("available") else None,
            "spend_last_30_days_ils": spend}


def _leads(client_id: int, channels: dict) -> dict:
    card = ((channels or {}).get("by_channel") or {}).get("leads") or {}
    out = {"status": card.get("status"), "counts": card.get("key_numbers") or {}}
    try:
        from agents.crm_agent import get_status
        crm = get_status(client_id)
        out["crm"] = {"connected": bool(crm.get("connected")), "vendor": crm.get("vendor_label", "")}
    except Exception as e:
        _warn(f"client {client_id}: crm status failed: {type(e).__name__}", client_id=client_id)
    return out


def _approvals(client_id: int) -> dict:
    from agents.engagement_agent import get_suggestions
    from core import agent_actions
    pending = get_suggestions(client_id, status="pending", limit=10)
    return {"waiting_for_client": [{"suggestion_id": s.get("id"), "title": s.get("title", ""),
                                    "kind": s.get("kind", "")} for s in pending],
            "open_action_cards": [{"id": c["id"], "action": c["action"], "status": c["status"]}
                                  for c in agent_actions.open_cards(client_id, actor="admin")]}


def _website(client_id: int) -> dict:
    from agents.website_agent import get_site_overview
    overview = _ok(get_site_overview(client_id))
    if not overview.get("connected"):
        return {"connected": False}
    posts = overview.get("recent_posts") or []
    return {"connected": True, "site_url": overview.get("site_url", ""),
            "site_name": overview.get("site_name", ""), "seo_plugin": overview.get("seo_plugin"),
            "recent_posts": [{"title": p.get("title", ""), "status": p.get("status")} for p in posts[:5]],
            "drafts": sum(1 for p in posts if p.get("status") == "draft")}


LANDING_VERSIONS_LISTED = 5


def _landing_versions(client_id: int, page_id) -> list:
    from core import landing_pages
    try:
        rows = landing_pages.list_versions(client_id, int(page_id))[:LANDING_VERSIONS_LISTED]
    except Exception:
        return []
    return [{"version": r.get("version"), "source": r.get("source", ""),
             "date": str(r.get("created_at") or "")[:10]} for r in rows]


def _landing_pages(client_id: int) -> dict:
    """The client's landing pages exactly as the dashboard section shows them
    — the ONLY source the chat may name a page or draft from (an empty list
    means there is none). Everything the chat's landing actions name (page
    ids, version numbers) comes from here."""
    from agents.landing_page_agent import dashboard_payload
    payload = dashboard_payload(client_id)
    pages = payload.get("pages") or []
    return {"used": payload.get("used", len(pages)), "included": payload.get("included"),
            "can_create": payload.get("can_create", False),
            "domain_mode": (payload.get("domain") or {}).get("mode"),
            "domain_hostname": (payload.get("domain") or {}).get("hostname", ""),
            # id: what a landing action names; url only when live (the Ads
            # agent may use it as a destination); views/calls: last 30 days;
            # status "draft" = written, not live (never call it published)
            "pages": [{"id": p.get("id"), "title": p.get("title", ""), "goal": p.get("goal", ""),
                       "status": p.get("status"),
                       "url": p.get("url") if p.get("status") == "published" else "",
                       "created": str(p.get("created_at") or "")[:10],
                       "leads": p.get("leads", 0), "views_30d": p.get("views"),
                       "calls_30d": p.get("calls"), "whatsapp_30d": p.get("whatsapp"),
                       "current_version": p.get("current_version"),
                       "live_version": p.get("published_version") if p.get("status") == "published" else None,
                       "has_unpublished_changes": p.get("has_unpublished_changes", False),
                       "images": p.get("images") or [],
                       "versions": _landing_versions(client_id, p.get("id"))}
                      for p in pages]}


def _media(client_id: int) -> dict:
    from agents.media_agent import get_monthly_usage
    return get_monthly_usage(client_id)


def _connected_folders(client_id: int) -> dict:
    """The client's connected Drive folders (core/drive_folders) and what the
    real-asset index holds in them (core/drive_assets) — a SUMMARY, never
    the file list: each connected folder with its role, status, item counts
    and counts by media type, plus subfolders the client gave another role
    or excluded. The agents search the files themselves (find_assets) when
    they produce; this is what they answer "what do you have of mine?" from."""
    from core import drive_assets, drive_folders
    conns = drive_folders.load(client_id)
    if not conns:
        return {"connected": False, "folders": []}
    state = drive_assets._load(client_id)
    live = [i for i in (state.get("items") or {}).values() if i.get("state") not in drive_assets.OUT_STATES]
    by_id = {c["id"]: c for c in conns}

    def counts(items: list) -> dict:
        out = {"items": len(items), "indexed": 0, "images": 0, "videos": 0}
        for i in items:
            out["indexed"] += i.get("state") == "indexed"
            out["videos" if i.get("media_type") == "video" else "images"] += 1
        return out

    usable = [i for i in live if not (by_id.get(i.get("connection_id")) or {}).get("excluded_effective")]
    folders = []
    for root in (c for c in conns if not c.get("parent_connection_id")):
        subs = [c for c in conns if c.get("parent_connection_id") == root["id"]]
        folders.append({
            "name": root.get("display_name", ""), "role": root.get("role", ""), "status": root.get("status", ""),
            "indexed_for_agents": root.get("role") != "social_output",
            **counts([i for i in usable if i.get("root_id") == root["id"]]),
            "subfolders": len(subs),
            "subfolders_with_another_role": [
                {"name": s.get("display_name", ""), "role": s.get("role", ""),
                 **counts([i for i in usable if i.get("connection_id") == s["id"]])}
                for s in subs if s.get("role_source") == "override" and not s.get("excluded_effective")][:20],
            "excluded_subfolders": sum(1 for s in subs if s.get("excluded"))})
    total = counts(usable)
    job = state.get("job") or {}
    return {"connected": True, "folders": folders, "total": total,
            "index_running": job.get("state") in ("queued", "running"),
            "free_items_left": max(0, drive_assets.allowance(client_id, state) - int(state["meter"].get("items") or 0))
            if "meter" in state else None}


MEDIA_SUBFOLDERS_READ = 8
MEDIA_VIDEOS_LISTED = 10
MEDIA_IMAGES_LISTED = 10


def _media_folder(client_id: int, fresh: bool = False) -> dict:
    """What is IN the client's Drive media folder (the Media tab's own
    listing, drive_mirror — cached there too): counts by kind, the newest
    videos (with the Drive id an upload proposal must name — never shown to
    the client — whether each fits the upload size cap, its date and whether
    it was already sent to their TikTok drafts), and today's YouTube uploads
    against the per-client cap. Without it, "can you upload a video from my
    media?" had no fact to answer from (2026-10-22). `fresh`: list Drive
    now, past drive_mirror's cache (a chat turn about a video — see
    media_turn)."""
    from core import drive_mirror
    from core.video_limits import VIDEO_UPLOAD_MAX_MB, fits, tiktok_sendable
    root = drive_mirror.list_folder(client_id, refresh=fresh)
    if not root.get("exists"):
        return {"exists": False}
    _ok(root)
    files = list(root.get("files") or [])
    folders = root.get("folders") or []
    for folder in folders[:MEDIA_SUBFOLDERS_READ]:
        page = drive_mirror.list_folder(client_id, folder["id"], refresh=fresh)
        if not page.get("error"):
            files += page.get("files") or []
    counts = {}
    for f in files:
        counts[f.get("kind", "file")] = counts.get(f.get("kind", "file"), 0) + 1
    videos = sorted((f for f in files if f.get("kind") == "video"),
                    key=lambda f: f.get("modified_time") or "", reverse=True)
    images = sorted((f for f in files if f.get("kind") == "image"),
                    key=lambda f: f.get("modified_time") or "", reverse=True)
    try:
        # The newest across the WHOLE tree (videos/tiktok/… included) — the
        # listing above reaches one level only (2026-11-11, docs/DRIVE-PULL.md)
        videos = drive_mirror.newest(client_id, "video", MEDIA_VIDEOS_LISTED, refresh=fresh)
        images = drive_mirror.newest(client_id, "image", MEDIA_IMAGES_LISTED, refresh=fresh)
    except Exception as e:
        _warn(f"client {client_id}: whole-tree media listing failed, one level used: {type(e).__name__}",
              client_id=client_id)
    try:
        from core import agent_actions
        sent = agent_actions.tiktok_sent_files(client_id)
    except Exception as e:
        _warn(f"client {client_id}: tiktok_sent_files failed: {type(e).__name__}", client_id=client_id)
        sent = {}
    out = {"exists": True, "counts": counts,
           # Newest first. sent_to_tiktok_on = the date it already went to
           # their TikTok drafts ("" = never): "send a different one" means
           # one WITHOUT it, never the one sent last
           "videos": [{"drive_file_id": v.get("id", ""), "name": v.get("name", ""),
                       "modified": str(v.get("modified_time") or "")[:16],
                       "size_mb": round(v["size"] / 1048576, 1) if v.get("size") else None,
                       "uploadable": fits(v.get("size")),
                       # no size cap for TikTok (owner's policy, core/video_limits)
                       "tiktok_uploadable": tiktok_sendable(v.get("size")),
                       "sent_to_tiktok_on": sent.get(v.get("id", ""), "")}
                      for v in videos[:MEDIA_VIDEOS_LISTED]],
           # The newest images (e.g. photos uploaded in a chat) — what
           # create_presenter_from_photos is proposed with
           "images": [{"drive_file_id": i.get("id", ""), "name": i.get("name", ""),
                       "modified": str(i.get("modified_time") or "")[:10]}
                      for i in images[:MEDIA_IMAGES_LISTED]],
           "upload_max_mb": VIDEO_UPLOAD_MAX_MB,
           # These lists are the NEWEST only; a file the client names that is not
           # here is found by name with the find_media_file card — never "I can't see it"
           "listed": "newest_only",
           "complete": len(folders) <= MEDIA_SUBFOLDERS_READ and not root.get("next_page_token")}
    try:
        from agents.youtube_content_agent import DAILY_UPLOADS_PER_CLIENT, uploads_today
        out["youtube_uploads_today"] = uploads_today(client_id)
        out["youtube_daily_upload_cap"] = DAILY_UPLOADS_PER_CLIENT
    except Exception as e:
        _warn(f"client {client_id}: uploads_today failed: {type(e).__name__}", client_id=client_id)
    return out


def _package(client_id: int) -> dict:
    """The purchased services, plus the capabilities uallak offers that they
    do NOT include (`not_in_package`) — so an agent explains those and offers
    the upgrade instead of acting as if they don't exist. Nothing is listed
    as outside the package when the package can't be read."""
    from core.client_journey import capabilities_outside, required_connections
    checklist = required_connections(client_id)
    readable = bool(checklist.get("resolved"))
    services = checklist.get("services") or []
    return {"readable": readable, "services": services,
            "not_in_package": capabilities_outside(services) if readable else []}


def cached_package(client_id: int) -> dict:
    """The package section through the snapshot's cache (None-safe: {} when
    unreadable — then nothing is offered as in or out of the package)."""
    value, ok = _section(client_id, "package", lambda: _package(client_id), False)
    return value if ok and value else {}


def _team_requests(client_id: int) -> list:
    """The client's requests to the team and where each stands
    (core/agent_actions.team_requests_view)."""
    from core import agent_actions
    return agent_actions.team_requests_view(client_id)


def _site_security(client_id: int) -> dict:
    """PHP2Shell status of the client's WordPress site(s) as last checked —
    patched / vulnerable / unknown / not_checked. verified_safe is always
    False: the check reads a header, which is the host's claim, not proof."""
    from core import php_exposure
    return php_exposure.site_security_fact(client_id)


def _site_updates(client_id: int) -> dict:
    """Plugin/theme updates waiting on the client's WordPress site, with
    compatibility flags, and whether WE can run them (core/site_updates).
    {"connected": False} when no site is connected."""
    from core import site_updates
    return site_updates.for_agent(client_id)


# ─── The snapshot ────────────────────────────────────────────────────────────

def _section(client_id: int, name: str, fetch, refresh: bool):
    hit = _cache.get((client_id, name))
    ttl = SECTION_TTL.get(name, DEFAULT_TTL)
    if hit and not refresh and hit[0] > time.time() - ttl:
        return hit[1], True
    try:
        value = fetch()
    except Exception as e:
        _warn(f"client {client_id}: section {name} failed: {type(e).__name__}: {str(e)[:200]}",
              client_id=client_id, section=name)
        try:                                               # data that will not load reaches the operator (deduped)
            from core import technical_escalation
            technical_escalation.fault(SERVICE_NAME, f"client {client_id}: the account read '{name}' failed to load "
                                                     f"({type(e).__name__})")
        except Exception:
            pass
        return None, False
    _cache[(client_id, name)] = (time.time(), value)
    return value, True


# A chat message about a video / TikTok / the media folder: the media list
# the model picks a drive_file_id from is read from Drive NOW (2026-11-09 —
# with up to ~8 minutes of caching a video just added to Drive was missing,
# and "send a different video" sent the previous one again)
_MEDIA_TURN = re.compile(
    r"tik\s*tok|טיקטוק|טיק טוק|video|clip|reel|סרטון|סרטונים|וידאו|קליפ|ריל|מדיה|media|drive|דרייב|"
    r"vidéo|فيديو|تيك|видео|тикток", re.IGNORECASE)


def media_turn(message) -> bool:
    return bool(_MEDIA_TURN.search(str(message or "")))


# Every section of the snapshot, in the order the model reads them
SECTIONS = ("channels", "connections", "tracking", "google_campaigns", "meta_campaigns", "budget",
            "leads", "approvals", "website", "landing_pages", "media", "media_folder", "connected_folders", "package",
            "site_security", "site_updates", "outreach", "creative_tools", "voice", "team_requests",
            "store", "website_traffic")


def snapshot(client_id: int, refresh: bool = False, fresh_media: bool = False) -> dict:
    """Never raises. Keys starting with "_" are for code only (for_model
    strips them): `_failed` lists the sections that could not be read.
    `fresh_media`: the media_folder section only is read past every cache."""
    state, failed = {"as_of": _now()}, []

    def section(name, fetch):
        def run():
            import time
            from core import chat_timing
            t = time.perf_counter()
            try:
                return _section(client_id, name, fetch, refresh or (fresh_media and name == "media_folder"))
            finally:
                chat_timing.note_read("state." + name, time.perf_counter() - t)     # measurement only (core/chat_timing)
        return run

    # Every section is its own read (several of them a live call to an outside
    # provider) — run TOGETHER since 2026-11-11 (core/parallel, docs/CHAT-SPEED.md):
    # a cold snapshot costs the slowest section, not the sum of ~20. Only
    # tracking / budget / leads need `channels`, so they start once it's in.
    from core import parallel
    from core.round2_flags import analytics_enabled
    channels_future = parallel.submit(section("channels", lambda: _channels(client_id)))
    independent = {
        "connections": lambda: _connections(client_id),
        "google_campaigns": lambda: _google_campaigns(client_id),
        "meta_campaigns": lambda: _meta_campaigns(client_id),
        "approvals": lambda: _approvals(client_id),
        "website": lambda: _website(client_id),
        "landing_pages": lambda: _landing_pages(client_id),
        "media": lambda: _media(client_id),
        "media_folder": lambda: _media_folder(client_id, fresh=fresh_media),
        "connected_folders": lambda: _connected_folders(client_id),
        "package": lambda: _package(client_id),
        "site_security": lambda: _site_security(client_id),
        "site_updates": lambda: _site_updates(client_id),
        "outreach": lambda: _outreach(client_id),
        "creative_tools": lambda: _creative_tools(client_id),
        "voice": lambda: _voice(client_id),
        "team_requests": lambda: _team_requests(client_id),
        "store": lambda: _store(client_id),
    }
    if analytics_enabled():
        independent["website_traffic"] = lambda: _website_traffic(client_id)
    futures = {name: parallel.submit(section(name, fetch)) for name, fetch in independent.items()}
    try:
        channels, channels_ok = channels_future.result()
    except Exception:
        channels, channels_ok = None, False
    results = {"channels": (channels, channels_ok)}
    if channels_ok and channels is not None:
        for name, fetch in (("tracking", lambda: _tracking(client_id, channels)),
                            ("budget", lambda: _budget(client_id, channels)),
                            ("leads", lambda: _leads(client_id, channels))):
            futures[name] = parallel.submit(section(name, fetch))
    else:
        futures["tracking"] = parallel.submit(section("tracking", lambda: _tracking(client_id, None)))
        results["budget"] = results["leads"] = (None, False)
    for name, future in futures.items():
        try:
            results[name] = future.result()
        except Exception:
            results[name] = (None, False)
    # the same key order as before, so the model's view reads the same way
    for name in SECTIONS:
        if name not in results:
            continue
        value, ok = results[name]
        if ok:
            state[name] = value
        else:
            failed.append(name)
    state["_failed"] = failed
    return state


def _website_traffic(client_id: int) -> dict:
    """Visitors from the client's GA4 property (round 2, ANALYTICS_ENABLED) —
    figures AND trends, the trends computed in core/site_traffic, never by a
    model. A failed read raises so the section lands in _failed (a data
    topic), never as failure text in the prompt."""
    from core import site_traffic
    t = site_traffic.traffic(client_id)
    if t.get("error"):
        raise RuntimeError(f"traffic read failed: {t.get('reason')}")
    return site_traffic.for_agent(t)


def _creative_tools(client_id: int) -> dict:
    """Each creative tool on its own (core/vendor_tools): status, consent and
    the video provider choice. Never a key, not even its last 4 characters,
    and never the vendor's name: an agent repeats what it reads, so `label`
    here is the client-facing name (vendor_tools.client_label)."""
    from core import avatar_video, vendor_tools
    tools = {tool: {k: v for k, v in view.items() if k not in ("last4", "client_label")}
             | {"label": view.get("client_label") or ""}
             for tool, view in vendor_tools.statuses(client_id).items()}
    return {"tools": tools, "video_providers": avatar_video.providers_view(client_id)}


def _voice(client_id: int) -> dict:
    """The client's voice recordings (core/voice_recordings) — so an agent
    never answers "I can't see your recordings". Raises when the folder is
    unreadable: a data gap, never a fake 0."""
    from core import voice_recordings
    return voice_recordings.for_agent(client_id)


def _outreach(client_id: int) -> dict:
    """The Gmail agent's outreach (core/outreach_tracker.for_agent): counts,
    drafts waiting, and the businesses a follow-up may be PROPOSED for. Only
    for clients with the Gmail agent package."""
    from core import gmail_agent_plan
    if not gmail_agent_plan.entitled(client_id):
        return {"in_plan": False}
    from core import outreach_tracker
    return {"in_plan": True, **outreach_tracker.for_agent(client_id)}


def cached_section(client_id: int, name: str):
    """ONE section through the same cache snapshot() uses — for a persona's
    own reads (support_agent._media_reads), so the snapshot that follows in
    the same turn is a cache hit, not a second Drive/vendor read. None when
    the read failed (never cached, never shown to a model)."""
    fetchers = {"creative_tools": _creative_tools, "voice": _voice}
    value, ok = _section(client_id, name, lambda: fetchers[name](client_id), False)
    return value if ok else None


def for_model(state: dict) -> dict:
    return {k: v for k, v in (state or {}).items() if not k.startswith("_")}


def failed_topics(state: dict) -> set:
    return {SECTION_TOPIC[s] for s in (state or {}).get("_failed", []) if s in SECTION_TOPIC}


def failed_sections(state: dict) -> list:
    return list((state or {}).get("_failed", []))
