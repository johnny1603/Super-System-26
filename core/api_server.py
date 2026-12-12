import asyncio
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import (HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse,
                               StreamingResponse)
from pydantic import BaseModel

# Before ANY Supabase client exists: short retry for dropped Supabase
# connections (httpx RemoteProtocolError / ConnectionTerminated), every module
from core import db_retry
db_retry.install()
# ...and, on that same choke point, no new rows for a client being deleted
from core import deletion_guard
deletion_guard.install()

from supabase import create_client as _supabase_create_client, Client

from agents.keys_agent import inject_all_keys, validate_keys
inject_all_keys()
validate_keys()

from agents.onboarding_agent import run_full_onboarding
from agents.master_agent import alert
from agents.monitor_agent import run_deep_scan
from agents.architect_agent import (
    is_agent_active, create_new_agent, suspend_agent, propose_agent_deletion
)
from agents.client_agent import (
    create_client, get_client, get_client_by_email, list_clients, update_client_status, update_client_package,
    complete_onboarding,
    add_account, get_accounts, upsert_account, remove_accounts,
    assign_agent, get_client_agents, update_agent_status,
    log_activity, get_activity,
    log_communication, get_communications,
    create_login_code, get_active_login_code, increment_login_code_attempts, mark_login_code_used,
    public_client,
)
from core.email_service import (
    send_client_report, send_admin_alert, send_payment_confirmation, send_login_code,
    send_account_closed, send_account_transferred,
)
from core.paypal_service import (
    create_subscription, verify_webhook_signature, get_subscription_status,
    get_plan, create_plan, revise_subscription_plan, list_subscription_transactions,
    create_invoice, cancel_subscription,
)
from core.session import (
    create_session_token, verify_session_token,
    create_oauth_state_token, verify_oauth_state_token,
    create_admin_session_token, verify_admin_session_token,
    create_lead_capture_token, verify_lead_capture_token,
    session_token_version, create_google_login_state, verify_google_login_state,
    create_google_link_token, verify_google_link_token,
    create_wp_connect_state, verify_wp_connect_state,
    create_wc_auth_state, verify_wc_auth_state, verify_store_purchase_token,
    create_admin_view_token, verify_admin_view_token, admin_session_fingerprint, admin_view_mode,
)
from core import admin_view
from core import client_auth
from core import manager_identity
from core import google_ads_service
from core import meta_service
from core import tiktok_service
from core import admin_service
from core import drive_service
from core import lead_tracking
from core import client_leads as client_leads_service
from core import export_service

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    db: Client = _supabase_create_client(
        os.environ["SUPABASE_URL"],
        os.environ["SUPABASE_SERVICE_KEY"],
    )
except Exception as _e:
    print(f"FATAL: Supabase failed to initialize — {_e}")
    raise

app = FastAPI()

# The text-slide renderer needs raqm (FriBidi + HarfBuzz) to shape Hebrew:
# checked once at startup — missing = a loud log line + an admin alert, and
# every render refuses (core/slide_renderer.startup_check never raises)
try:
    from core import slide_renderer as _slide_renderer
    _slide_renderer.startup_check()
except Exception as _e:
    print(f"[slide_renderer] STARTUP CHECK FAILED: {type(_e).__name__}: {_e}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# StaticFiles sends Last-Modified + ETag but no Cache-Control, so browsers
# apply HEURISTIC freshness (10% of the file's age) and reuse an old page for
# hours without asking us — after a deploy the admin kept running a /admin/
# that predated the Control Room demo buttons. "no-cache" = revalidate on
# every load; the ETag makes that a cheap 304 when nothing changed.
@app.middleware("http")
async def _revalidate_pages(request: Request, call_next):
    response = await call_next(request)
    if ("cache-control" not in response.headers
            and (response.headers.get("content-type", "").startswith("text/html")
                 or request.url.path.startswith("/assets/"))):
        response.headers["Cache-Control"] = "no-cache"
    return response

# Every /api/ request is timed (core/request_timing): the server time per route, kept in this instance's memory for
# the owner's table (scripts/page_speed_report.sh) and sent back as a Server-Timing header. Durations and route
# templates only. The event loop is watched too: a blocking `async def` handler queues every other request BEFORE
# its time is measured, and only the loop's own lateness shows that.
_ID_SEGMENT = re.compile(r"/\d+(?=/|$)")

async def _loop_sampler():
    import asyncio
    from core import request_timing
    loop = asyncio.get_running_loop()
    while True:
        busy, before = request_timing.in_flight(), loop.time()
        await asyncio.sleep(request_timing.LAG_SAMPLE_SECONDS)
        request_timing.note_lag((loop.time() - before - request_timing.LAG_SAMPLE_SECONDS) * 1000, busy)

@app.middleware("http")
async def _time_requests(request: Request, call_next):
    from core import request_timing
    if request_timing.claim_sampler():
        import asyncio
        asyncio.get_running_loop().create_task(_loop_sampler())
    ticket = request_timing.begin()
    try:
        response = await call_next(request)
    except Exception as e:
        request_timing.abandon(ticket)
        # A route that died - a scheduler job included - reaches the operator (core/technical_escalation.fault):
        # the route TEMPLATE and the error's type only, off the event loop, never able to mask the error itself
        try:
            import asyncio
            from core import technical_escalation
            died = getattr(request.scope.get("route"), "path", "") or _ID_SEGMENT.sub("/{id}", request.url.path)
            if died.startswith("/api/") and not died.startswith("/api/voice/"):
                asyncio.get_running_loop().run_in_executor(
                    None, technical_escalation.fault, "route",
                    f"{request.method} {died} died with an unhandled error ({type(e).__name__})")
        except Exception:
            pass
        raise
    # the route TEMPLATE ("/api/client/actions/{action_id}"), never the address that was asked for
    route = getattr(request.scope.get("route"), "path", "") or _ID_SEGMENT.sub("/{id}", request.url.path)
    ms = request_timing.end(ticket, request.method, route, response.status_code)
    if route.startswith("/api/"):
        response.headers["Server-Timing"] = f"app;dur={ms}"
    return response

app.mount("/chat", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "onboarding"), html=True), name="chat")
app.mount("/terms", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "terms"), html=True), name="terms")
# Public, no login: the privacy policy URL on the Google OAuth consent screen
# (English at /privacy/, Hebrew at /privacy/he/). Scope disclosures must match
# docs/GOOGLE-SCOPES.md.
app.mount("/privacy", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "privacy"), html=True), name="privacy")
app.mount("/dashboard", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "client"), html=True), name="client_dashboard")
app.mount("/login", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "login"), html=True), name="login")
app.mount("/admin", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "admin"), html=True), name="admin")
app.mount("/profile", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "profile"), html=True), name="profile")
# Shared static assets (i18n engine etc.) used across the per-page mounts
app.mount("/assets", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "assets")), name="assets")

# Starlette's Mount("/login") only matches paths UNDER the mount ("/login/...").
# The bare "/login" falls through every mount and API route to the root "/"
# landing mount (registered last), which looks up a "login" file that doesn't
# exist and 404s - before the router's redirect_slashes fallback ever gets a
# chance. Same family as the earlier /admin and /terms trailing-slash 404s;
# fixed here for every mounted page. /login matters most - it's the exact link
# in the payment-confirmation and welcome emails.
def _bare_path_redirect(page: str):
    async def _redirect(request: Request):
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=f"{page}/{query}")
    return _redirect

for _page in ("/chat", "/terms", "/privacy", "/dashboard", "/login", "/admin", "/profile"):
    app.get(_page, include_in_schema=False)(_bare_path_redirect(_page))

def _require_admin_key(request: Request):
    """Guards internal/admin endpoints - everything that isn't part of the public
    sales chat, login, PayPal callback flow, or a client's own session-gated
    dashboard/chat. Fails closed if ADMIN_KEY isn't set."""
    admin_key = os.environ.get("ADMIN_KEY", "")
    if not admin_key or request.headers.get("X-Admin-Key") != admin_key:
        raise HTTPException(status_code=401, detail="Not authorized")

_admin_only = [Depends(_require_admin_key)]

class OnboardingRequest(BaseModel):
    answers: dict
    client_email: str = ""
    client_name: str = ""
    language: str = "he"  # sales-chat page's active uallakI18n language - no client row
                          # exists yet at proposal time, so this rides along explicitly
    lead_id: str = ""     # the lead the chat opened on arrival (core/lead_tracking); empty
                          # when tracking never started, which must not lose the proposal

def _sales_cost_owner(lead_id: str):
    """Pre-signup model cost belongs to the chat session: its lead id, or an
    anonymous session id when tracking never started (core/cost_tracker; the
    lead's costs move to the client on conversion)."""
    from core.cost_tracker import cost_owner
    import uuid as _uuid
    return cost_owner(lead_id=(lead_id or "").strip() or f"anon-{_uuid.uuid4().hex[:12]}")

@app.post("/api/onboarding")
def onboarding(req: OnboardingRequest):
    # The answers are stored on the lead row and sent to the models: a key or
    # password typed into any answer is [REDACTED] first (core/redaction)
    from core.redaction import redact_obj
    req.answers = redact_obj(req.answers)
    try:
        # Timed and alerted when slow (core/intake_sla): the number the landing page states must come from here
        from core import intake_sla
        with intake_sla.proposal(req.lead_id):
            with _sales_cost_owner(req.lead_id):
                result = run_full_onboarding(req.answers)
        proposal = result["proposal"]
        review = result.get("review", {})
        if is_agent_active("master_agent") and not review.get("approved", True):
            alert("proposal", review.get("issues", []))

        # שמירה ב-DB — נשמור את המסלול הזול ביותר כבסיס להשוואה בטבלה
        packages = proposal.get("packages", [])
        cheapest = min(packages, key=lambda pkg: pkg.get("monthly_management_total", 0)) if packages else {}
        lead_fields = {
            "client_email": req.client_email,
            "client_name": req.client_name,
            "answers": req.answers,
            "proposal": proposal,
            "approved": bool(proposal.get("approved")),
            "setup_fee": cheapest.get("setup_fee_total", 0),
            "monthly_fee": cheapest.get("monthly_management_total", 0),
            "language": req.language,
        }
        # The chat already opened this lead on arrival, carrying its traffic
        # source — fold the proposal into THAT row so attribution stays attached.
        # The insert fallback matters: a blocked/failed /api/lead/start must cost
        # us the attribution, never the proposal itself.
        try:
            attached = lead_tracking.attach_proposal(req.lead_id, lead_fields)
        except Exception as lead_err:
            # Caught, not propagated: without this the fallback below is
            # unreachable on the exact failure it exists for.
            print(f"[lead] attach_proposal failed (non-fatal): {lead_err}")
            attached = False
        if not attached:
            db.table("leads").insert({
                "created_at": datetime.now().isoformat(), **lead_fields,
            }).execute()

        # שליחת מיילים
        send_admin_alert(req.answers, proposal)
        if req.client_email:
            send_client_report(req.client_email, req.client_name, proposal, req.language)

        return {"success": True, "data": result}
    except Exception as e:
        import traceback
        traceback.print_exc()
        # The prospect just answered every question and waited minutes. Before
        # this, nobody was told and the chat sat on a dead "something went
        # wrong". Now: the team hears about it with the lead id (their answers
        # are on the lead row via /api/lead/message), and the page offers a
        # retry with the same answers (dashboard/onboarding fetchProposal).
        from core import chat_fallback
        chat_fallback.alert_handoff(
            chat_fallback.KIND_TECHNICAL, "onboarding_agent",
            f"proposal build failed for a prospect who finished the sales chat "
            f"({type(e).__name__}: {str(e)[:200]}) — reach out if they don't retry. "
            f"Email: {req.client_email or 'not given yet'}.",
            persona="sales", lead_id=req.lead_id, issue_key="technical:sales:proposal")
        raise HTTPException(status_code=503, detail={"code": "ERR_PROPOSAL_UNAVAILABLE"})

@app.get("/api/leads", dependencies=_admin_only)
async def get_leads():
    result = db.table("leads").select("*").order("created_at", desc=True).execute()
    return {"leads": result.data}

# ─── Lead tracking (public — same tier as the sales chat these come from) ────
# Opening the lead row on ARRIVAL rather than at proposal time is the whole
# point: it is what makes traffic source, first-contact time and drop-off
# knowable at all. Both endpoints swallow their own failures — a tracking
# problem must never take the sales chat down with it.

class LeadStartRequest(BaseModel):
    attribution: dict = {}   # utm_*, click ids, referrer, landing_path — all browser-supplied
    language: str = "he"

@app.post("/api/lead/start")
def lead_start(req: LeadStartRequest):
    try:
        return {"success": True, "data": lead_tracking.start_lead(req.attribution, req.language)}
    except Exception as e:
        print(f"[lead] start failed (non-fatal): {e}")
        return {"success": False, "data": {"lead_id": ""}}

class LeadMessageRequest(BaseModel):
    lead_id: str
    role: str        # user | assistant
    content: str

@app.post("/api/lead/message")
def lead_message(req: LeadMessageRequest):
    try:
        return lead_tracking.record_message(req.lead_id, req.role, req.content)
    except Exception as e:
        print(f"[lead] message failed (non-fatal): {e}")
        return {"success": False}

@app.get("/api/leads/volume-scan", dependencies=_admin_only)
def leads_volume_scan():
    # Daily scheduler job: refresh every active client's lead volume + tier,
    # alert once on a first-time tier crossing, and check uallak's own Supabase
    # footprint. Plain `def` — it walks every client and hits cached ad APIs.
    from core.lead_volume import run_volume_scan
    try:
        return {"success": True, "data": run_volume_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/monitor/scan", dependencies=_admin_only)
def monitor_scan():
    if not is_agent_active("monitor_agent"):
        return {"success": False, "skipped": True, "reason": "monitor_agent is suspended"}
    try:
        report = run_deep_scan()
        return {"success": True, "data": report}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class CreateAgentRequest(BaseModel):
    need_description: str

class SuspendAgentRequest(BaseModel):
    agent_name: str
    reason: str

class ProposeDeleteRequest(BaseModel):
    agent_name: str
    reason: str

@app.post("/api/architect/create", dependencies=_admin_only)
def architect_create(req: CreateAgentRequest):
    try:
        result = create_new_agent(req.need_description)
        return {"success": True, "data": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/architect/suspend", dependencies=_admin_only)
async def architect_suspend(req: SuspendAgentRequest):
    result = suspend_agent(req.agent_name, req.reason)
    return {"success": True, "data": result}

@app.post("/api/architect/propose-deletion", dependencies=_admin_only)
async def architect_propose_deletion(req: ProposeDeleteRequest):
    result = propose_agent_deletion(req.agent_name, req.reason)
    return {"success": True, "data": result}

# ─── Checkout ─────────────────────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    client_name: str
    client_email: str = ""
    client_phone: str = ""
    client_address: str = ""
    business_name: str = ""
    business_tax_id: str = ""
    package_id: str = ""
    package_name: str = ""
    setup_fee_total: int = 0
    monthly_management_total: int = 0
    language: str = "he"  # the sales-chat page's active uallakI18n language at checkout time
    lead_id: str = ""     # exact lead->client link, replacing the guess below

@app.post("/api/checkout")
async def checkout(req: CheckoutRequest):
    try:
        client = create_client(req.client_name, req.client_email, req.client_phone, req.package_name,
                                req.client_address, req.business_name, req.business_tax_id,
                                req.language)
        client_id = client["id"]
        update_client_status(client_id, "pending_payment")
        try:                     # the intake agent drafts the brand brief (core/brand_brief, scheduler minute)
            from core import brand_brief
            brand_brief.request_draft(client_id, "onboarding")
        except Exception as brief_err:
            print(f"[checkout] brand brief draft not queued (non-fatal): {type(brief_err).__name__}")

        # Link the lead to the client it became. lead_id makes this exact — it is
        # the chat session's own key, so concurrent chats can no longer be
        # confused for each other.
        #
        # The old newest-contactless-lead guess survives ONLY as the fallback for
        # a browser that never got a lead row (blocked request, /api/lead/start
        # failure). It is wrong under concurrency, which is exactly why it is now
        # the second choice rather than the only one.
        try:
            linked = lead_tracking.mark_converted(req.lead_id, client_id,
                                                  req.client_email, req.client_name)
            if not linked:
                recent_lead = (
                    db.table("leads").select("id")
                    .eq("client_email", "")
                    .order("created_at", desc=True)
                    .limit(1)
                    .execute()
                )
                if recent_lead.data:
                    db.table("leads").update({
                        "client_email": req.client_email,
                        "client_name": req.client_name,
                        "client_id": client_id,
                        "status": "converted",
                        "converted_at": datetime.now(timezone.utc).isoformat(),
                    }).eq("id", recent_lead.data[0]["id"]).execute()
        except Exception as backfill_err:
            print(f"[checkout] lead backfill failed (non-fatal): {backfill_err}")

        plan_name = f"uallak ניהול חודשי — {req.package_name}" if req.package_name else "uallak ניהול חודשי"
        subscription = create_subscription(
            client_id=client_id,
            plan_name=plan_name,
            amount=req.monthly_management_total,
            currency="ILS",
            setup_fee=req.setup_fee_total,
        )

        log_activity(client_id, "paypal_service", "subscription_created", {
            "package_id": req.package_id,
            "package_name": req.package_name,
            "setup_fee_total": req.setup_fee_total,
            "monthly_management_total": req.monthly_management_total,
        }, subscription)

        return {"success": True, "data": {
            "client_id": client_id,
            "approve_url": subscription["approve_url"],
            "subscription_id": subscription["subscription_id"],
        }}
    except Exception as e:
        import traceback
        traceback.print_exc()
        # A prospect who chose a package and wants to PAY hit a wall. The page
        # tells them the team will reach out (no automatic retry: every attempt
        # creates a client row) - and this alert is what makes that true.
        from core import chat_fallback
        chat_fallback.alert_handoff(
            chat_fallback.KIND_TECHNICAL, "paypal_service",
            f"CHECKOUT FAILED for a ready-to-pay prospect ({type(e).__name__}: {str(e)[:200]}) — "
            f"contact them: {req.client_name}, {req.client_phone}, {req.client_email}, "
            f"package '{req.package_name}' (₪{req.setup_fee_total} setup + "
            f"₪{req.monthly_management_total}/mo).",
            persona="sales", lead_id=req.lead_id,
            issue_key=f"technical:sales:checkout:{chat_fallback.question_key(req.client_email or req.client_phone)}")
        raise HTTPException(status_code=500, detail={"code": "ERR_CHECKOUT_FAILED"})

def _mark_paid_and_notify(client_id: int, subscription_id: str = None, source: str = "unknown"):
    """Flip a client to active and send the payment confirmation email - idempotent, so it's
    safe to call from both the browser redirect (/api/payment-success, immediate but not
    verifiable) and the PayPal webhook (authoritative once signature verification is set up),
    without sending the client a duplicate email."""
    client = get_client(client_id)
    if not client:
        print(f"[{source}] client {client_id} not found")
        return
    if client.get("status") == "active":
        print(f"[{source}] client {client_id} already active - skipping duplicate notification")
        return
    update_client_status(client_id, "active")
    log_activity(client_id, "paypal_service", "payment_confirmed", {"subscription_id": subscription_id, "source": source}, {})
    if client.get("email"):
        send_payment_confirmation(client["email"], client.get("name", ""), client_id)

    # Setup fee amount/package only live on the subscription_created activity row
    # (see admin_service._fee_map) - there is no dedicated billing table.
    sub_created = next(
        (a for a in get_activity(client_id, limit=50) if a.get("action_type") == "subscription_created"),
        None,
    )
    details = (sub_created or {}).get("details", {})
    setup_fee = details.get("setup_fee_total") or 0
    package_name = details.get("package_name") or client.get("package", "")
    if setup_fee:
        try:
            invoice = create_invoice(
                client_id=client_id,
                amount=setup_fee,
                description=f"uallak — דמי הקמה{f' ({package_name})' if package_name else ''}",
                client_name=client.get("name", ""),
                client_email=client.get("email", ""),
                address=client.get("address", ""),
                business_name=client.get("business_name", ""),
                business_tax_id=client.get("business_tax_id", ""),
            )
            log_activity(client_id, "paypal_service", "invoice_sent", {"setup_fee": setup_fee}, invoice)
        except Exception as invoice_err:
            print(f"[{source}] invoice creation failed for client {client_id} (non-fatal): {invoice_err}")
            log_activity(client_id, "paypal_service", "invoice_failed", {"error": str(invoice_err)}, {})

    print(f"[{source}] client {client_id} marked active, confirmation email sent")

@app.get("/api/payment-success")
def payment_success(client_id: int, subscription_id: str = None):
    try:
        if not subscription_id:
            print(f"[payment_success] client {client_id}: no subscription_id in redirect - not activating")
            return RedirectResponse(url="/chat/?payment=pending")

        sub_status = get_subscription_status(subscription_id)
        if sub_status.get("status") != "ACTIVE":
            print(f"[payment_success] client {client_id}: subscription {subscription_id} "
                  f"status={sub_status.get('status')} - not activating yet")
            return RedirectResponse(url="/chat/?payment=pending")

        _mark_paid_and_notify(client_id, subscription_id, source="payment_success_redirect")
        return RedirectResponse(url="/chat/?payment=success")
    except Exception as e:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/chat/?payment=error")

_INVOICE_NUMBER_RE = re.compile(r"^INV-(\d+)-\d+$")

def _client_id_from_invoice_number(invoice_number: str):
    """Recover the client id from our own invoice_number scheme
    (f"INV-{client_id}-{timestamp}", see paypal_service.create_invoice) —
    invoice webhook resources carry no custom_id/custom field the way
    subscription resources do, so the number itself IS the correlation key."""
    match = _INVOICE_NUMBER_RE.match((invoice_number or "").strip())
    return int(match.group(1)) if match else None


def _invoice_reconciliation_state(client_id: int, invoice_number: str) -> str:
    """'paid' | 'cancelled' | 'unresolved' — the newest matching event for
    this invoice_number among this client's own activity. Append-only, same
    idiom as every other status derivation in this codebase (newest-row-
    wins, e.g. _client_subscription_info) — no in-place update of the
    original invoice_sent row; a new event row IS the status update here."""
    for entry in get_activity(client_id, limit=200):
        if entry.get("agent_name") != "paypal_service":
            continue
        if (entry.get("details") or {}).get("invoice_number") != invoice_number:
            continue
        action = entry.get("action_type")
        if action == "invoice_paid":
            return "paid"
        if action == "invoice_cancelled":
            return "cancelled"
    return "unresolved"


@app.post("/api/paypal/webhook")
async def paypal_webhook(request: Request):
    body = await request.body()
    try:
        event = json.loads(body)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    webhook_id = os.environ.get("PAYPAL_WEBHOOK_ID", "")
    if webhook_id:
        if not verify_webhook_signature(dict(request.headers), body, webhook_id):
            print("[paypal webhook] signature verification FAILED - rejecting event")
            raise HTTPException(status_code=400, detail="Invalid webhook signature")
    else:
        print("[paypal webhook] PAYPAL_WEBHOOK_ID not set - skipping signature verification "
              "(register the webhook in the PayPal dashboard, then set this env var)")

    event_type = event.get("event_type", "")
    resource = event.get("resource", {})
    print(f"[paypal webhook] received event_type={event_type}")

    ACTIVATION_EVENTS = {
        "BILLING.SUBSCRIPTION.ACTIVATED",
        "BILLING.SUBSCRIPTION.RE-ACTIVATED",
        "PAYMENT.SALE.COMPLETED",
    }
    # A failed charge is a lost-sale moment - SOS ladder, not just a log line
    PAYMENT_FAILURE_EVENTS = {
        "BILLING.SUBSCRIPTION.PAYMENT.FAILED",
        "PAYMENT.SALE.DENIED",
        "BILLING.SUBSCRIPTION.SUSPENDED",  # PayPal suspends after repeated failures
    }
    # The client can also cancel from paypal.com directly, bypassing our
    # closure/transfer flows entirely - if we miss that, we keep treating them
    # as an active paying client (counting them in MRR, running their agents)
    CANCELLATION_EVENTS = {"BILLING.SUBSCRIPTION.CANCELLED"}
    if event_type in ACTIVATION_EVENTS | PAYMENT_FAILURE_EVENTS | CANCELLATION_EVENTS:
        client_id_raw = resource.get("custom_id") or resource.get("custom")
        if client_id_raw:
            try:
                client_id = int(client_id_raw)
                if deletion_guard.is_deleting(client_id):
                    # Admin deletion in progress / done: nothing may re-activate
                    # or re-create anything for this id. Acknowledged, not acted on.
                    print(f"[paypal webhook] client {client_id} is being deleted - {event_type} ignored")
                elif event_type in ACTIVATION_EVENTS:
                    _mark_paid_and_notify(client_id, resource.get("id"), source="paypal_webhook")
                elif event_type in CANCELLATION_EVENTS:
                    client = get_client(client_id)
                    # Our own close/transfer flows also trigger this event, but
                    # they set the status to closed/transferred - if the status
                    # is anything else, the cancellation came from outside the
                    # system. (A webhook that races our own flow mid-request may
                    # slip through and raise a spurious alert - harmless, the
                    # flow overwrites the status right after.)
                    if client and client.get("status") not in ("closed", "transferred", "cancelled"):
                        update_client_status(client_id, "cancelled")
                        log_activity(client_id, "paypal_service", "subscription_cancelled",
                                     {"source": "paypal_webhook"}, {"subscription_id": resource.get("id")})
                        alert("paypal_webhook", [
                            f"client {client_id} subscription {resource.get('id')} was cancelled on "
                            f"PayPal's side (outside the dashboard flows) - follow up with the client"
                        ])
                else:
                    from agents.engagement_agent import notify_payment_failure
                    notify_payment_failure(client_id, event_type)
            except (TypeError, ValueError):
                print(f"[paypal webhook] could not parse client_id from custom_id={client_id_raw}")
        else:
            print(f"[paypal webhook] event {event_type} had no custom_id on resource - skipping")

    # Invoice events (setup fees — original checkout AND the avatar add-on,
    # both created via paypal_service.create_invoice). Invoice resources
    # carry no custom_id the way subscription resources do — the invoice
    # NUMBER (our own "INV-{client_id}-{ts}" scheme) is the correlation key.
    INVOICE_PAID_EVENTS = {"INVOICING.INVOICE.PAID"}
    INVOICE_CANCELLED_EVENTS = {"INVOICING.INVOICE.CANCELLED"}
    if event_type in INVOICE_PAID_EVENTS | INVOICE_CANCELLED_EVENTS:
        # Docs-derived resource shape (never verified against a live invoice
        # webhook) — detail.invoice_number is what we set at creation;
        # top-level fallback in case the payload nests differently in
        # practice, same defensive style as the custom_id/custom fallback above.
        invoice_number = (resource.get("detail") or {}).get("invoice_number") or resource.get("invoice_number", "")
        client_id = _client_id_from_invoice_number(invoice_number)
        if not client_id:
            print(f"[paypal webhook] {event_type}: could not recover client_id from "
                  f"invoice_number={invoice_number!r} - skipping")
        elif deletion_guard.is_deleting(client_id):
            print(f"[paypal webhook] client {client_id} is being deleted - {event_type} ignored")
        elif event_type in INVOICE_PAID_EVENTS:
            paid_amount = (resource.get("amount") or {}).get("value")
            log_activity(client_id, "paypal_service", "invoice_paid",
                         {"invoice_number": invoice_number, "amount": paid_amount},
                         {"paypal_invoice_id": resource.get("id"), "source": "paypal_webhook"})
            print(f"[paypal webhook] client {client_id}: invoice {invoice_number} PAID")
        else:  # cancelled
            log_activity(client_id, "paypal_service", "invoice_cancelled",
                         {"invoice_number": invoice_number}, {"paypal_invoice_id": resource.get("id")})
            alert("paypal_webhook", [
                f"client {client_id}: invoice {invoice_number} was CANCELLED on PayPal's side "
                "before payment - follow up on collecting this fee another way"])

    return {"success": True}

# ─── Invoice aging (unpaid setup-fee follow-up) ──────────────────────────────

INVOICE_UNPAID_ALERT_DAYS = 7

def run_invoice_aging_scan() -> dict:
    """Cron entry point: any invoice_sent row older than
    INVOICE_UNPAID_ALERT_DAYS with no matching invoice_paid/invoice_cancelled
    event yet gets ONE alert to Johnny (flag-once dedup via
    invoice_unpaid_flagged — a standing unpaid invoice doesn't need a fresh
    alert every scan). PayPal has no 'invoice aging' webhook event, so this
    is the only way an unpaid invoice surfaces at all beyond someone
    checking the PayPal dashboard by hand."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=INVOICE_UNPAID_ALERT_DAYS)).isoformat()
    rows = (db.table("client_activity").select("client_id,details,created_at")
            .eq("agent_name", "paypal_service").eq("action_type", "invoice_sent")
            .lte("created_at", cutoff).order("created_at", desc=True).limit(500).execute().data or [])

    summary = {"invoices_checked": 0, "alerts_raised": 0}
    for row in rows:
        client_id = row.get("client_id")
        invoice_number = (row.get("details") or {}).get("invoice_number")
        if not (client_id and invoice_number):
            continue
        summary["invoices_checked"] += 1
        if _invoice_reconciliation_state(client_id, invoice_number) != "unresolved":
            continue
        already_flagged = any(
            (e.get("details") or {}).get("invoice_number") == invoice_number
            for e in get_activity(client_id, limit=200)
            if e.get("agent_name") == "paypal_service" and e.get("action_type") == "invoice_unpaid_flagged")
        if already_flagged:
            continue
        log_activity(client_id, "paypal_service", "invoice_unpaid_flagged",
                     {"invoice_number": invoice_number, "sent_at": row.get("created_at")}, {})
        alert("paypal_webhook", [
            f"client {client_id}: invoice {invoice_number} (sent {row.get('created_at', '')[:10]}) "
            f"is still unpaid after {INVOICE_UNPAID_ALERT_DAYS}+ days - follow up on collecting it"])
        summary["alerts_raised"] += 1
    print(f"[invoice_aging_scan] done - {summary}")
    return summary

@app.get("/api/paypal/invoice-aging-scan", dependencies=_admin_only)
def paypal_invoice_aging_scan():
    try:
        return {"success": True, "data": run_invoice_aging_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class ObjectionRequest(BaseModel):
    text: str
    answers: dict = {}
    empathy_final: dict = {}
    packages: list = []
    lead_id: str = ""     # who to name in a handoff alert (prospects have no client row)
    language: str = "he"  # the sales page's UI language - tie-breaker for the fixed reply

def _prospect_contact(answers: dict) -> str:
    # Whatever the chat has collected so far, so the team can actually reach a
    # prospect whose question was handed off - there is no client row yet
    picked = {k: answers.get(k) for k in ("business_name", "name", "phone", "email") if answers.get(k)}
    return f" Known so far: {picked}." if picked else ""

@app.post("/api/handle-objection")
def handle_objection_endpoint(req: ObjectionRequest):
    # The sales chat's only free-text turn. Never a dead end: an out-of-scope
    # question is answered in the closer's voice AND handed to the team; a
    # failure gets the fixed in-voice handoff and the packages are shown again.
    from core import chat_fallback
    from core.redaction import looks_like_secret, redact_obj
    if looks_like_secret(req.text):
        # A key/password pasted into the sales chat: warm fixed reply, no
        # model call, nothing of it forwarded anywhere
        from core.chat_guard import secret_reply
        return {"success": True, "reply": secret_reply(req.text)}
    req.answers = redact_obj(req.answers)
    try:
        from agents.onboarding_agent import handle_objection, get_api_key
        with _sales_cost_owner(req.lead_id):
            result = handle_objection(req.text, req.packages, req.answers, req.empathy_final, get_api_key())
        reply = (result.get("reply") or "").strip()
        if result.get("out_of_scope"):
            chat_fallback.alert_handoff(
                chat_fallback.KIND_OUT_OF_SCOPE, "onboarding_agent",
                f'prospect asked: "{req.text[:400]}".{_prospect_contact(req.answers)}',
                persona="sales", lead_id=req.lead_id)
            if not reply:
                reply = chat_fallback.out_of_scope_reply(
                    "sales", chat_fallback.detect_language(req.text, req.language))
        if not reply:
            raise RuntimeError("closer returned an empty reply")
        return {"success": True, "reply": reply}
    except Exception as e:
        import traceback
        traceback.print_exc()
        chat_fallback.alert_handoff(
            chat_fallback.KIND_TECHNICAL, "onboarding_agent",
            f'sales-chat objection reply failed ({type(e).__name__}: {str(e)[:200]}). '
            f'Prospect wrote: "{req.text[:300]}".{_prospect_contact(req.answers)}',
            persona="sales", lead_id=req.lead_id,
            issue_key=f"technical:sales:objection:{chat_fallback.question_key(req.text)}")
        # success stays True: this IS a reply the chat should show, not an error
        return {"success": True, "degraded": True,
                "reply": chat_fallback.technical_reply(
                    "sales", chat_fallback.detect_language(req.text, req.language))}

class ReactionRequest(BaseModel):
    question_text: str = ""
    answer_text: str = ""
    lead_id: str = ""   # cost attribution (core/cost_tracker)

@app.post("/api/reaction")
def reaction_endpoint(req: ReactionRequest):
    try:
        from agents.onboarding_agent import get_reaction, get_api_key
        with _sales_cost_owner(req.lead_id):
            reaction = get_reaction(req.question_text, req.answer_text, get_api_key())
        return {"success": True, "reaction": reaction}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"success": False, "reaction": ""}


# ─── Clients ──────────────────────────────────────────────────────────────────

class CreateClientRequest(BaseModel):
    name: str
    email: str = ""
    phone: str = ""
    package: str = ""

class UpdateStatusRequest(BaseModel):
    status: str

class AddAccountRequest(BaseModel):
    platform: str
    account_id: str = ""
    access_token: str = ""
    status: str = "active"

class AssignAgentRequest(BaseModel):
    agent_name: str

class UpdateAgentStatusRequest(BaseModel):
    agent_name: str
    status: str

class LogActivityRequest(BaseModel):
    agent_name: str
    action_type: str
    details: dict = {}
    result: dict = {}

class LogCommunicationRequest(BaseModel):
    direction: str
    channel: str
    content: str

@app.post("/api/clients", dependencies=_admin_only)
async def api_create_client(req: CreateClientRequest):
    try:
        client = create_client(req.name, req.email, req.phone, req.package)
        try:                     # the intake agent drafts the brand brief (core/brand_brief)
            from core import brand_brief
            brand_brief.request_draft(client["id"], "onboarding")
        except Exception as brief_err:
            print(f"[clients] brand brief draft not queued (non-fatal): {type(brief_err).__name__}")
        return {"success": True, "data": public_client(client)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/clients", dependencies=_admin_only)
async def api_list_clients(status: str = None):
    try:
        return {"success": True, "data": [public_client(c) for c in list_clients(status)]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/clients/{client_id}", dependencies=_admin_only)
async def api_get_client(client_id: int):
    client = get_client(client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    return {"success": True, "data": public_client(client)}

# ─── Client login (email + one-time code, no passwords) ──────────────────────

class LoginRequestCodeRequest(BaseModel):
    email: str

# Offboarded clients are hard-locked out of the dashboard (business decision,
# 2026-07): their archive lives in Google Drive, not behind a login. Their
# data export was attached to the closure/transfer confirmation email.
OFFBOARDED_STATUSES = ("closed", "transferred")

def _locked_out(client: dict) -> bool:
    """No login and no session: offboarded, or an admin deletion has started
    (status 'deleting', or the deletion marker when that status write failed)."""
    return (not client or client.get("status") in OFFBOARDED_STATUSES + ("deleting",)
            or deletion_guard.is_deleting(client.get("id")))

@app.post("/api/login/request-code")
async def login_request_code(req: LoginRequestCodeRequest):
    try:
        client = get_client_by_email(req.email.strip())
        # Same generic response for an offboarded account as for an unknown
        # email - no code is sent, and nothing is revealed
        if client and _locked_out(client):
            client = None
        if client:
            code = f"{secrets.randbelow(1_000_000):06d}"
            expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
            create_login_code(client["id"], code, expires_at)
            send_login_code(client["email"], client.get("name", ""), code, client["id"])
    except Exception as e:
        import traceback
        traceback.print_exc()
    # Always a generic response - never reveal whether the email exists
    return {"success": True, "message": "אם קיים חשבון עם המייל הזה, שלחנו אליו קוד התחברות"}

class LoginVerifyCodeRequest(BaseModel):
    email: str
    code: str

MAX_LOGIN_CODE_ATTEMPTS = 5

@app.post("/api/login/verify-code")
async def login_verify_code(req: LoginVerifyCodeRequest, response: Response):
    invalid = HTTPException(status_code=401, detail={"code": "ERR_INVALID_CODE"})

    client = get_client_by_email(req.email.strip())
    if _locked_out(client):
        raise invalid

    login_code = get_active_login_code(client["id"])
    if not login_code:
        raise invalid

    if login_code.get("failed_attempts", 0) >= MAX_LOGIN_CODE_ATTEMPTS:
        raise invalid

    expires_at = login_code["expires_at"].replace("Z", "+00:00")
    if datetime.fromisoformat(expires_at) < datetime.now(timezone.utc):
        raise invalid

    if login_code["code"] != req.code.strip():
        new_count = increment_login_code_attempts(login_code["id"], login_code.get("failed_attempts", 0))
        if new_count >= MAX_LOGIN_CODE_ATTEMPTS:
            mark_login_code_used(login_code["id"])  # invalidate after too many wrong guesses
        raise invalid

    mark_login_code_used(login_code["id"])
    client_auth.mark_email_verified(client)
    _set_session_cookie(response, client["id"], client.get("session_version"))
    return {"success": True}

def _set_session_cookie(response: Response, client_id: int, session_version=0):
    response.set_cookie(
        key="session",
        value=create_session_token(client_id, int(session_version or 0)),
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=30 * 24 * 60 * 60,
        path="/",
    )

def _admin_view_client(request: Request):
    """The client an admin is viewing through "enter as client"
    (core/admin_view), or None. Valid only with the admin session that opened it."""
    token = request.cookies.get(admin_view.COOKIE)
    if not token:
        return None
    return verify_admin_view_token(token, request.cookies.get("admin_session"))

def _simulating_new(request: Request) -> bool:
    """Admin "view as a brand-new client" (core/new_client_view): the read
    endpoints answer as if nothing were connected or started. Admin view only."""
    from core import new_client_view
    token = request.cookies.get(admin_view.COOKIE)
    return bool(token) and admin_view_mode(token, request.cookies.get("admin_session")) == new_client_view.MODE

def _request_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "")

def _admin_view_audit(request: Request, event: str, client_id: int, detail: str = ""):
    admin_view.audit(event, client_id, admin_session_fingerprint(request.cookies.get("admin_session")),
                     _request_ip(request), detail)

def _require_session(request: Request) -> int:
    # Admin "enter as client" first: READ-ONLY, by endpoint allowlist. It is
    # never a client session — the client's own cookie, password and login
    # codes are untouched (core/admin_view).
    viewed = _admin_view_client(request)
    if viewed is not None:
        endpoint = getattr(request.scope.get("endpoint"), "__name__", "")
        if not admin_view.allowed(endpoint, request.method):
            raise HTTPException(status_code=403, detail={"code": "ERR_ADMIN_VIEW_READ_ONLY"})
        if _locked_out(get_client(viewed)):
            raise HTTPException(status_code=401, detail="Not authenticated")
        return int(viewed)
    token = request.cookies.get("session")
    client_id = verify_session_token(token)
    if not client_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    # Hard lock: a closed/transferred client is out even with a still-valid
    # session cookie on another device (cookies live 30 days; the status check
    # is what actually ends access everywhere). One extra DB read per request -
    # fine at current volume.
    client = get_client(client_id)
    if _locked_out(client):
        raise HTTPException(status_code=401, detail="Not authenticated")
    # A password change/reset bumps session_version - every cookie issued
    # before it stops working (a missing column reads as 0 = no change)
    if session_token_version(token) != int(client.get("session_version") or 0):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return client_id

# ─── Passwords, signup and Google sign-in (core/client_auth) ─────────────────
# "Signup" here is credential setup on the client row checkout ALREADY created
# (name/email/phone were collected there, before PayPal) - never a second door
# that creates accounts. An email that matches no client gets the same generic
# answer as one that does.

def _login_client(email: str) -> dict:
    email = (email or "").strip()
    client = get_client_by_email(email) or get_client_by_email(email.lower())
    if _locked_out(client):
        return {}
    return client

_auth_not_ready_alerted_at = 0.0

def _auth_not_ready(e: Exception):
    # alert() has no dedup and every login attempt would hit this - once an hour
    # per instance is plenty to make the missing migration impossible to miss
    global _auth_not_ready_alerted_at
    print(f"[client_auth] {e}")
    if time.time() - _auth_not_ready_alerted_at > 3600:
        _auth_not_ready_alerted_at = time.time()
        alert("client_auth", [f"client auth unavailable - run migrations/2026-10-13-client-auth.sql: {e}"])
    return HTTPException(status_code=503, detail={"code": "ERR_AUTH_NOT_READY"})

class PasswordLoginRequest(BaseModel):
    email: str
    password: str

@app.post("/api/login/password")
def login_password(req: PasswordLoginRequest, response: Response):
    # Plain def: scrypt is deliberately slow and must not block the event loop
    client = _login_client(req.email)
    try:
        problem = client_auth.verify_password_login(client, req.password) if client else "ERR_INVALID_CREDENTIALS"
    except client_auth.AuthNotReadyError as e:
        raise _auth_not_ready(e)
    if problem:
        time.sleep(0.5)  # cheap brute-force damper on top of the per-client lockout
        raise HTTPException(status_code=401, detail={"code": problem})
    _set_session_cookie(response, client["id"], client.get("session_version"))
    return {"success": True}

class SignupRequestCodeRequest(BaseModel):
    email: str

@app.post("/api/signup/request-code")
def signup_request_code(req: SignupRequestCodeRequest):
    """Step 1 of post-payment setup AND of forgot-password: email a code that
    step 2 trades for a password. Same login_codes table and attempt limits as
    code login, so it opens no new guessing surface."""
    try:
        client = _login_client(req.email)
        if client:
            code = f"{secrets.randbelow(1_000_000):06d}"
            expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
            create_login_code(client["id"], code, expires_at)
            send_login_code(client["email"], client.get("name", ""), code, client["id"], purpose="password")
    except Exception:
        import traceback
        traceback.print_exc()
    return {"success": True}

class SignupCompleteRequest(BaseModel):
    email: str
    code: str
    password: str
    name: str = ""
    phone: str = ""

@app.post("/api/signup/complete")
def signup_complete(req: SignupCompleteRequest, response: Response):
    client = _login_client(req.email)
    if not client:
        raise HTTPException(status_code=401, detail={"code": "ERR_INVALID_CODE"})
    try:
        result = client_auth.set_password_with_code(client, req.code, req.password,
                                                    MAX_LOGIN_CODE_ATTEMPTS, req.name, req.phone)
    except client_auth.AuthNotReadyError as e:
        raise _auth_not_ready(e)
    if not result["success"]:
        status = 401 if result["code"] == "ERR_INVALID_CODE" else 400
        raise HTTPException(status_code=status, detail={"code": result["code"]})
    _set_session_cookie(response, client["id"], result["session_version"])
    return {"success": True}

GOOGLE_LOGIN_NONCE_COOKIE = "g_login_nonce"
# The pending first-link step (core/client_auth.complete_google_link). Same
# path as the nonce cookie, so both reach only the google-login endpoints.
GOOGLE_LINK_COOKIE = "g_link_pending"
GOOGLE_LOGIN_COOKIE_PATH = "/api/oauth/google-login"

def _google_login_cookie(response, name: str, value: str):
    # Lax, not Strict: the callback is a top-level navigation FROM Google,
    # which Strict would strip the cookie from
    response.set_cookie(name, value, max_age=600, httponly=True, secure=True,
                        samesite="lax", path=GOOGLE_LOGIN_COOKIE_PATH)

def _clear_google_login_cookies(response):
    for name in (GOOGLE_LOGIN_NONCE_COOKIE, GOOGLE_LINK_COOKIE):
        response.delete_cookie(name, path=GOOGLE_LOGIN_COOKIE_PATH)

@app.get("/api/oauth/google-login/start")
def google_login_start():
    nonce = secrets.token_urlsafe(24)
    response = RedirectResponse(url=client_auth.google_login_url(create_google_login_state(nonce)))
    _google_login_cookie(response, GOOGLE_LOGIN_NONCE_COOKIE, nonce)
    return response

@app.get("/api/oauth/google-login/callback")
def google_login_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    def fail(reason: str):
        # cancelled | expired | no_account | unavailable — the login page
        # words each one precisely
        response = RedirectResponse(url=f"/login/?google_error={reason}")
        _clear_google_login_cookies(response)
        return response

    if error or not code:
        return fail("cancelled")
    nonce = request.cookies.get(GOOGLE_LOGIN_NONCE_COOKIE, "")
    if not verify_google_login_state(state, nonce):
        return fail("expired")
    def no_account(identity: dict):
        # One deduped admin alert saying WHY: masked email, verified flag,
        # what matched and that client's status — never the full address,
        # a token or a code. A failure here must not change the redirect.
        try:
            line = client_auth.no_account_alert_text(
                client_auth.google_no_account_diagnosis(identity, _locked_out))
            if line:
                alert("client_auth", [line])
        except Exception as e:
            print(f"[google_login] no_account diagnosis failed: {type(e).__name__}")
        return fail("no_account")

    try:
        identity = client_auth.google_identity(code)
        client = client_auth.find_client_for_google(identity)
        if _locked_out(client):
            return no_account(identity)
        outcome = client_auth.google_callback_outcome(client, identity)
        if outcome == "refuse":
            return no_account(identity)
        if outcome == "link_code":
            # First Google sign-in to this account: nothing is linked and no
            # session is set until the emailed code proves the inbox
            pending = client_auth.start_google_link(client, identity)
            response = RedirectResponse(url="/login/?google_link=1")
            _google_login_cookie(response, GOOGLE_LINK_COOKIE, create_google_link_token(
                pending["client_id"], pending["sub"], pending["code_id"], nonce))
            _google_login_cookie(response, GOOGLE_LOGIN_NONCE_COOKIE, nonce)   # 10 more minutes
            return response
        client_auth.mark_email_verified(client)
    except client_auth.AuthNotReadyError as e:
        _auth_not_ready(e)
        return fail("unavailable")
    except Exception as e:
        import traceback
        traceback.print_exc()
        # The exception CLASS tells "migration pending" (AuthNotReadyError,
        # handled above) from a Google/SMTP/DB failure; never the code or a token
        alert("client_auth", [f"Google sign-in failed after consent - {type(e).__name__}: {str(e)[:300]}"])
        return fail("unavailable")
    response = RedirectResponse(url="/dashboard/")
    _clear_google_login_cookies(response)
    _set_session_cookie(response, client["id"], client.get("session_version"))
    return response

class GoogleLinkCodeRequest(BaseModel):
    code: str

@app.post("/api/oauth/google-login/verify-code")
def google_login_verify_code(req: GoogleLinkCodeRequest, request: Request, response: Response):
    """Step 2 of a FIRST Google sign-in: the emailed code links the Google
    identity and signs in. The pending token comes only from its HttpOnly
    cookie (bound to the sign-in nonce cookie); wrong codes count against the
    same login_codes attempt limit as code login."""
    pending = verify_google_link_token(request.cookies.get(GOOGLE_LINK_COOKIE, ""),
                                       request.cookies.get(GOOGLE_LOGIN_NONCE_COOKIE, ""))
    if not pending:
        raise HTTPException(status_code=401, detail={"code": "ERR_LINK_EXPIRED"})
    client = get_client(pending["client_id"])
    if _locked_out(client):
        raise HTTPException(status_code=401, detail={"code": "ERR_LINK_EXPIRED"})
    try:
        result = client_auth.complete_google_link(client, pending["sub"], pending["code_id"],
                                                  req.code, MAX_LOGIN_CODE_ATTEMPTS)
    except client_auth.AuthNotReadyError as e:
        raise _auth_not_ready(e)
    if not result["success"]:
        failed = JSONResponse(status_code=401, content={"detail": {"code": result["code"]}})
        if result["code"] != "ERR_INVALID_CODE":
            # Nothing left to try with this token — start over with Google
            _clear_google_login_cookies(failed)
        return failed
    _clear_google_login_cookies(response)
    _set_session_cookie(response, client["id"], client.get("session_version"))
    return {"success": True, "redirect": "/dashboard/"}

@app.get("/api/client/account")
def client_account(request: Request):
    client = get_client(_require_session(request))
    return {"success": True, "data": {
        "email": client.get("email", ""),
        "has_password": client_auth.has_password(client),
        "google_linked": bool(client.get("google_sub")),
        "email_verified": bool(client.get("email_verified_at")),
        "billing_exempt": bool(client.get("billing_exempt")),
    }}

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

@app.post("/api/client/password")
def client_change_password(req: ChangePasswordRequest, request: Request, response: Response):
    """Change an EXISTING password (needs the current one). A client without a
    password sets their first one through /api/signup/* with their own email -
    the emailed code is the proof there, as everywhere else."""
    client = get_client(_require_session(request))
    try:
        result = client_auth.change_password(client, req.current_password, req.new_password)
    except client_auth.AuthNotReadyError as e:
        raise _auth_not_ready(e)
    if not result["success"]:
        raise HTTPException(status_code=400, detail={"code": result["code"]})
    # Every other device is now logged out; keep THIS one signed in
    _set_session_cookie(response, client["id"], result["session_version"])
    return {"success": True}

# What PayPal says about a subscription, for a client PAGE: the last value we read with the time it was read, at once;
# the next read happens behind it (core/stored_read). A page never waits for PayPal. Flows that ACT on a subscription
# (upgrade, cancel, closure) keep reading it live.
PAYPAL_VIEW_SECONDS = 900

def _stored_subscription(subscription_id: str) -> dict:
    from core import stored_read
    return stored_read.read(f"paypal_sub:{subscription_id}", lambda: get_subscription_status(subscription_id),
                            PAYPAL_VIEW_SECONDS, wait_first=False)

def _stored_transactions(subscription_id: str, start: str) -> dict:
    from core import stored_read
    return stored_read.read(
        f"paypal_tx:{subscription_id}",
        lambda: list_subscription_transactions(subscription_id, start, datetime.now(timezone.utc).isoformat()),
        PAYPAL_VIEW_SECONDS, wait_first=False)

def _stored_meta(*reads) -> dict:
    """What a page shows beside stored values: the OLDEST read time among them, whether a read is running behind
    the page, and `measured` False when any of them has no value yet (shown as not measured, never as empty)."""
    reads = [r for r in reads if r]
    times = [r["at"] for r in reads if r.get("at")]
    oldest = min(times) if times else ""
    return {"at": oldest, "at_israel": next((r["at_israel"] for r in reads if r.get("at") == oldest), "") if oldest else "",
            "refreshing": any(r.get("refreshing") for r in reads),
            "measured": bool(reads) and all(r.get("state") != "not_measured" for r in reads)}

@app.get("/api/dashboard")
def dashboard_data(request: Request):   # plain `def`: blocking reads must not hold the event loop
    client_id = _require_session(request)
    client = get_client(client_id)
    if not client:
        raise HTTPException(status_code=401, detail="Not authenticated")

    accounts = get_accounts(client_id)
    activity = get_activity(client_id, limit=100)

    # Derive monthly_fee + subscription_id from the checkout activity log - there's no
    # dedicated billing table yet, this is what was actually recorded at checkout time
    monthly_fee = None
    subscription_id = None
    for entry in activity:
        if entry.get("agent_name") == "paypal_service" and entry.get("action_type") == "subscription_cancelled":
            break  # closure/transfer cancelled the subscription - nothing live to show
        if entry.get("agent_name") == "paypal_service" and entry.get("action_type") == "subscription_created":
            details = entry.get("details") or {}
            monthly_fee = details.get("monthly_management_total")
            subscription_id = (entry.get("result") or {}).get("subscription_id")
            break  # activity is newest-first, so the first match is the most recent checkout

    next_billing_date, billing_stored = None, None
    if subscription_id:
        read = _stored_subscription(subscription_id)        # never waits for PayPal
        next_billing_date = (read.get("value") or {}).get("next_billing_time")
        billing_stored = _stored_meta(read)

    month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
    activity_month_count = sum(1 for e in activity if (e.get("created_at") or "") >= month_start)
    tour_completed = any(e.get("action_type") == "welcome_tour_completed" for e in activity)

    # Self-service "create a new site" progress, from activity already fetched
    # above — no extra query. None when a wordpress row is already active.
    website_provision_status = None
    if not any(a.get("platform") == "wordpress" and a.get("status") == "active" for a in accounts):
        from agents.website_agent import _provision_state_from_activity
        website_provision_status = _provision_state_from_activity(activity)

    # A GTM grant without every current scope (one made before
    # tagmanager.edit.containerversions was requested) can read but cannot
    # publish — the card asks for a calm reconnect instead of failing later
    gtm_needs_reconnect = False
    if any(a.get("platform") == "google_tagmanager" and a.get("status") == "active" for a in accounts):
        try:
            from agents.website_agent import gtm_missing_scopes
            gtm_needs_reconnect = bool(gtm_missing_scopes(client_id))
        except Exception as e:
            print(f"[dashboard] gtm scope check failed for client {client_id}: {e}")
    # A dead Google Ads grant (core/google_ads_health): the card must say
    # "reconnect", never "connected ✓". DB reads only, no Google call.
    google_ads_needs_reconnect = False
    if any(a.get("platform") == "google_ads" and a.get("status") == "active" for a in accounts):
        try:
            from agents.google_ads_agent import grant_needs_reconnect
            google_ads_needs_reconnect = grant_needs_reconnect(client_id)
        except Exception as e:
            print(f"[dashboard] google ads health check failed for client {client_id}: {type(e).__name__}")

    return {"success": True, "data": {
        "client": {
            "id": client.get("id"),
            "name": client.get("name"),
            "email": client.get("email"),
            "package": client.get("package"),
            "status": client.get("status"),
            "created_at": client.get("created_at"),
            # Chat persona choice (male|female|null) - set by the client via
            # /api/client/profile, never inferred from their name
            "owner_gender": client.get("owner_gender"),
            # Client-uploaded data: URL (resized in the browser before upload);
            # null until they set one. Requires the clients.profile_image column.
            "profile_image": client.get("profile_image"),
            # IANA zone the chat shows times in (clients.timezone, default
            # Asia/Jerusalem; "" → the browser's zone). dashboard/assets/chat-time.js
            "timezone": _client_timezone(client),
        },
        # The account manager the client chose (or the default until they do)
        # and the three to choose from — core/manager_identity is the only
        # source of names and faces; the page holds no copy of its own
        "manager": manager_identity.for_client(client, client.get("language") or "he"),
        "manager_options": manager_identity.options(client.get("language") or "he"),
        # the places a chat message may send the client to (core/destinations: the ONE registry)
        "destinations": _destinations_table(),
        "monthly_fee": monthly_fee,
        "next_billing_date": next_billing_date,
        # when that date was read from the payment provider (a stored value is never shown as live)
        "billing_stored": billing_stored,
        # Internal no-billing account: the billing UI says so instead of
        # showing an empty fee that looks like missing data
        "billing_exempt": bool(client.get("billing_exempt")),
        # Never ship stored credentials to the browser - the dashboard only
        # needs platform + status to paint the connection cards
        "connections": [{"platform": a.get("platform"), "status": a.get("status")}
                        for a in accounts],
        # Which Google Ads account is connected, as the client sees it in
        # Google Ads (123-456-7890). An account number, not a credential.
        "google_ads_customer_id": next(
            (google_ads_service.format_customer_id(a.get("account_id"))
             for a in accounts if a.get("platform") == "google_ads"
             and a.get("status") == "active" and a.get("account_id")), ""),
        "google_ads_account_name": _google_ads_account_name(client_id, accounts),
        "gtm_needs_reconnect": gtm_needs_reconnect,
        "google_ads_needs_reconnect": google_ads_needs_reconnect,
        # Google verification round 2 cards: hidden unless their flag is on
        # (core/round2_flags; Gmail also needs the Gmail agent package)
        "features": _round2_features(client_id),
        # Which agents' idle animation runs on drawn pose frames
        # (dashboard/assets/agent-life.js POSES; admin setting, cached 60 s)
        "pose_frames": _pose_frames(),
        # The Social tab's badge: items waiting for the owner (core/social_queue)
        "social_waiting": _social_waiting(client_id),
        # Admin "enter as client": the page shows the banner + Exit and turns
        # approve buttons into explicit staff buttons (core/admin_view)
        "admin_view": _admin_view_client(request) is not None,
        "website_provision_status": website_provision_status,  # None | 'requested' | 'failed'
        "activity": activity[:10],
        "activity_month_count": activity_month_count,
        "tour_completed": tour_completed,
    }} if not _simulating_new(request) else _new_client_dashboard(request, client, accounts, activity)

def _destinations_table() -> dict:
    from core import destinations
    return destinations.table()

def _new_client_dashboard(request: Request, client: dict, accounts: list, activity: list) -> dict:
    # The same answer rebuilt, then passed through the day-one view (core/new_client_view)
    from core import new_client_view
    data = {"client": {"id": client.get("id"), "name": client.get("name"), "email": client.get("email"),
                       "package": client.get("package"), "status": client.get("status"),
                       "created_at": client.get("created_at"), "owner_gender": client.get("owner_gender"),
                       "profile_image": client.get("profile_image"), "timezone": _client_timezone(client)},
            "manager": manager_identity.for_client(client, client.get("language") or "he"),
            "manager_options": manager_identity.options(client.get("language") or "he"),
            "destinations": _destinations_table(),
            "monthly_fee": None, "next_billing_date": None, "billing_exempt": bool(client.get("billing_exempt")),
            "features": _round2_features(client.get("id")), "pose_frames": _pose_frames(), "admin_view": True}
    return {"success": True, "data": new_client_view.dashboard(data)}

_TZ_NAME = re.compile(r"^(UTC|[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){1,2})$")

def _client_timezone(client: dict) -> str:
    """clients.timezone if it LOOKS like an IANA name, else "" (the browser's
    zone). Shape only: the browser's Intl checks the zone really exists, so
    this works without a tz database on the server."""
    value = str((client or {}).get("timezone") or "").strip()
    return value if len(value) <= 64 and _TZ_NAME.match(value) else ""

@app.patch("/api/clients/{client_id}/status", dependencies=_admin_only)
async def api_update_client_status(client_id: int, req: UpdateStatusRequest):
    try:
        return {"success": True, "data": update_client_status(client_id, req.status)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/clients/{client_id}/complete-onboarding", dependencies=_admin_only)
async def api_complete_onboarding(client_id: int):
    try:
        return {"success": True, "data": complete_onboarding(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/clients/{client_id}/accounts", dependencies=_admin_only)
async def api_add_account(client_id: int, req: AddAccountRequest):
    try:
        return {"success": True, "data": add_account(client_id, req.platform, req.account_id, req.access_token, req.status)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/clients/{client_id}/accounts", dependencies=_admin_only)
async def api_get_accounts(client_id: int):
    try:
        return {"success": True, "data": get_accounts(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/clients/{client_id}/agents", dependencies=_admin_only)
async def api_assign_agent(client_id: int, req: AssignAgentRequest):
    try:
        return {"success": True, "data": assign_agent(client_id, req.agent_name)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/clients/{client_id}/agents", dependencies=_admin_only)
async def api_get_client_agents(client_id: int):
    try:
        return {"success": True, "data": get_client_agents(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.patch("/api/clients/{client_id}/agents/status", dependencies=_admin_only)
async def api_update_agent_status(client_id: int, req: UpdateAgentStatusRequest):
    try:
        return {"success": True, "data": update_agent_status(client_id, req.agent_name, req.status)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/clients/{client_id}/activity", dependencies=_admin_only)
async def api_log_activity(client_id: int, req: LogActivityRequest):
    try:
        return {"success": True, "data": log_activity(client_id, req.agent_name, req.action_type, req.details, req.result)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/clients/{client_id}/activity", dependencies=_admin_only)
async def api_get_activity(client_id: int, limit: int = 50):
    try:
        return {"success": True, "data": get_activity(client_id, limit)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/clients/{client_id}/communications", dependencies=_admin_only)
async def api_log_communication(client_id: int, req: LogCommunicationRequest):
    try:
        return {"success": True, "data": log_communication(client_id, req.direction, req.channel, req.content)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/clients/{client_id}/communications", dependencies=_admin_only)
async def api_get_communications(client_id: int, limit: int = 50):
    try:
        return {"success": True, "data": get_communications(client_id, limit)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class ClientChatRequest(BaseModel):
    message: str
    persona: str = "general"  # general (concierge, full capabilities) or a
                              # PERSONAS key (google|meta|website|media) —
                              # specialist personas are READ-ONLY by
                              # construction (see support_agent's docstring)
    help_connection: str = ""  # a core/connection_help id — the "עזרה" button
    viewing: str = ""          # the report open beside the chat (core/report_viewing.KINDS); anything else is nothing

@app.get("/api/client/performance")
def client_performance(request: Request):
    # The "ביצועים" page: one status per channel (core/performance — the same
    # resolver future alerts reuse), paid windows, organic keywords. Plain
    # `def`: several platform reads; each is cached by its own reader.
    # The page never waits for a platform: the last page we built, with the time it was built, and the next build
    # runs behind it (core/stored_read). No page yet on this instance = `data: None` + `refreshing`, the page asks again.
    client_id = _require_session(request)
    from core import performance, stored_read
    read = stored_read.read(f"performance:{client_id}", lambda: performance.performance_page(client_id),
                            PERFORMANCE_VIEW_SECONDS, wait_first=False)
    return {"success": True, "data": read.get("value"), "stored": _stored_meta(read)}

PERFORMANCE_VIEW_SECONDS = 120

@app.get("/api/client/connection-help")
def client_connection_help(request: Request, lang: str = "he"):
    # Which connections have in-product help, so the dashboard renders the
    # "עזרה" buttons from config (inactive entries never show)
    _require_session(request)
    from core import connection_help
    return {"success": True, "data": connection_help.public_list(lang)}

@app.get("/api/client/connection-help/{connection_id}")
def client_connection_guide(connection_id: str, request: Request, lang: str = "he"):
    # The card's PRIMARY connect path: numbered steps, what the screen looks
    # like, direct links (from the config only), where the key is
    _require_session(request)
    from core import connection_help
    view = connection_help.guide_view(connection_id, lang)
    if not view:
        raise HTTPException(status_code=404, detail={"code": "no_guide"})
    return {"success": True, "data": view}

@app.post("/api/client/connection-help/{connection_id}/assist")
def client_connection_assist(connection_id: str, request: Request):
    # "Stuck? we'll do it with you": a staff request (admin alert, one per
    # client + connection a day), so the client is never left alone with a key
    # (the chat card request_connection_help sends the same request)
    client_id = _require_session(request)
    from core import connection_help
    try:
        return {"success": True, "data": connection_help.request_assist(client_id, connection_id)}
    except ValueError:
        raise HTTPException(status_code=404, detail={"code": "no_guide"})

class ConnectChatRequest(BaseModel):
    key: str
    step: str = "start"   # start | has | none | done

@app.post("/api/client/connect-chat")
def client_connect_chat(req: ConnectChatRequest, request: Request):
    # The card's ONE "חבר" button: one turn of the connect conversation in the
    # agent's chat (core/connection_catalog). Links come only from the
    # connection_catalog table. No key ever passes through here.
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    key = (req.key or "").strip()
    if not re.fullmatch(r"[a-z_]{1,40}", key) or req.step not in ("start", "has", "none", "done"):
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_REQUEST"})
    from core import agent_actions, connection_catalog
    lang = agent_actions._lang(client_id)   # the client's stored language, as the cards use
    result = connection_catalog.flow(client_id, key, req.step, lang=lang)
    if not result.get("show"):
        return {"success": True, "data": {"show": False}}
    from agents.client_agent import log_communication
    from agents.support_agent import persona_channel
    channel = persona_channel(result["persona"])
    chip = connection_catalog.chip_label(req.step, lang)
    if chip:
        log_communication(client_id, "inbound", channel, chip)
    for text in result.get("messages") or []:
        log_communication(client_id, "outbound", channel, text)
    if result.get("card_action"):
        # Chat automation (core/chat_automation): the pitch ends in ONE card, never a connect step
        proposal = agent_actions.propose(client_id, "client_chat", result["persona"],
                                         {"name": result["card_action"], "params": {}}, by_code=True,
                                         context={"language": lang})
        result = {**result, "card": proposal.get("card")}
    return {"success": True, "data": result}

@app.get("/api/connections/reminders", dependencies=_admin_only)
def cron_connection_reminders():
    # Daily (X-Admin-Key): at most ONE gentle reminder per client + connection, ever
    from core import connection_catalog
    return {"success": True, "data": connection_catalog.send_due_reminders()}

@app.get("/api/admin/connection-catalog")
def admin_connection_catalog(request: Request):
    _require_admin(request)
    from core import connection_catalog
    return {"success": True, "data": {"rows": connection_catalog.rows(fresh=True),
                                      "tiers": list(connection_catalog.TIERS)}}

class AdminCatalogUpdateRequest(BaseModel):
    tier: str = None
    signup_url: str = None
    pricing_url: str = None
    recommended_plan_note: str = None
    help_notes: str = None
    enabled: bool = None

@app.post("/api/admin/connection-catalog/{key}")
def admin_connection_catalog_update(key: str, req: AdminCatalogUpdateRequest, request: Request):
    # Change a link without a deploy. https only; audited.
    _require_admin(request)
    from core import connection_catalog
    changes = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        return {"success": True, "data": connection_catalog.admin_update(key, changes)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_VALUE", "field": str(e)})

@app.post("/api/client-chat")
def client_chat(req: ClientChatRequest, request: Request, background_tasks: BackgroundTasks):
    client_id = _require_session(request)
    # Per-message timing (core/chat_timing): measurement only, stored after
    # the reply via BackgroundTasks
    from core import chat_timing
    timing = chat_timing.start(client_id, (req.persona or "general").strip())
    try:
        # An answer to the client's OWN message is never held by the deep characterization
        # (core/characterization_hold); a card it would open still is
        from core import characterization_hold
        with characterization_hold.passing():
            return _client_chat_turn(req, client_id, background_tasks)
    finally:
        row = chat_timing.finish(timing)
        background_tasks.add_task(chat_timing.store, row)


def _client_chat_turn(req, client_id: int, background_tasks: BackgroundTasks):
    from core import chat_timing, report_viewing
    report_viewing.set_viewing(getattr(req, "viewing", ""))      # set on EVERY turn, so nothing is left from another
    try:
        from agents.support_agent import (PERSONAS, answer_persona_question,
                                           answer_support_question, persona_channel)
        persona = (req.persona or "general").strip()
        if persona != "general" and persona not in PERSONAS:
            raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_PERSONA"})
        # Each persona's messages are stored on their own channel, so the
        # conversation with (say) the Media specialist is fully separate from
        # the general concierge and every other specialist — persisted and
        # replayed independently (see support_agent.persona_channel).
        channel = persona_channel(persona)
        if chat_timing.current() is not None:
            chat_timing.current()["channel"] = channel
        # Before anything is stored or reaches a model: a credential is never
        # saved, an overlong message or a client past today's cap gets a fixed
        # warm reply (core/chat_guard)
        from core import chat_guard, chat_turns
        with chat_timing.stage("guard"):
            blocked = chat_guard.check(client_id, req.message)
            if blocked:
                log_communication(client_id, "inbound", channel, blocked["store_as"])
                log_communication(client_id, "outbound", channel, blocked["reply"])
                return {"success": True, "reply": blocked["reply"], "needs_human_followup": False,
                        "poll": False, "limited": blocked["code"]}
            own_row = log_communication(client_id, "inbound", channel, req.message)
            chat_turns.note_arrival(client_id, channel)
        # ONE turn at a time per conversation; messages sent close together are
        # answered together; a request whose message another turn already
        # answered returns `covered` (core/chat_turns)
        with chat_turns.Turn(client_id, channel, own_row, req.message) as turn:
            chat_timing.add_stage("queue", turn.queue_s)
            if turn.covered:
                chat_timing.flag("outcome", "covered")
                return {"success": True, "covered": True, "reply": "", "needs_human_followup": False,
                        "poll": False, "action": None}
            response = _client_chat_answer(req, client_id, persona, channel, turn.message, turn,
                                           background_tasks, answer_support_question,
                                           answer_persona_question)
            turn.done()
            chat_timing.flag("merged_messages", turn.merged)
            chat_timing.flag("restarted", turn.restarted)
            if turn.merged > 1:
                response["merged"] = turn.merged
            # frustration detection: AFTER the reply, never on its path (core/frustration)
            from agents.support_agent import frustration_check
            state = chat_timing.current() or {}
            import time as _time
            waited = _time.perf_counter() - state.get("t0", _time.perf_counter())
            background_tasks.add_task(frustration_check, client_id, channel, persona, turn.message, waited)
            return response
    except HTTPException:
        raise
    except Exception as e:
        # The agents never raise (core/chat_fallback), so this is the plumbing
        # around them - storing the message, the import. Still never a dead
        # end: an in-lane handoff line, an alert, and the chat carries on.
        import traceback
        traceback.print_exc()
        from core import chat_fallback
        persona = (req.persona or "general").strip()
        chat_fallback.alert_handoff(
            chat_fallback.KIND_TECHNICAL, "support_agent",
            f'client-chat endpoint failed ({type(e).__name__}: {str(e)[:200]}). '
            f'Client asked: "{req.message[:300]}"',
            client_id=client_id, persona=persona,
            issue_key=f"technical:{persona}:endpoint:{chat_fallback.question_key(req.message)}")
        # No DB read for the stored language here - the DB may be what broke
        language = chat_fallback.detect_language(req.message)
        reply = chat_fallback.technical_reply(persona, language)
        try:
            from agents.support_agent import persona_channel
            log_communication(client_id, "outbound", persona_channel(persona), reply)
        except Exception:
            pass  # best effort - the history write may be the very thing failing
        return {"success": True, "needs_human_followup": True, "reply": reply}


def _client_chat_answer(req, client_id, persona, channel, message, turn, background_tasks,
                        answer_support_question, answer_persona_question) -> dict:
    """The answer to one (possibly merged) turn. `message` is every
    unanswered message of this conversation, combined (core/chat_turns)."""
    from core import chat_timing
    with chat_timing.stage("guard"):
        # One store order's CUSTOMER details, asked explicitly: answered by
        # code from a live read, never by a model; the chat history keeps a
        # masked copy only (agents/store_agent.personal_answer, docs/STORE.md)
        from agents import store_agent
        personal = {}
        try:
            personal = store_agent.personal_answer(client_id, message)
        except Exception as e:
            print(f"[client-chat] store personal answer failed for client {client_id}: {type(e).__name__}")
        if personal:
            log_communication(client_id, "outbound", channel, personal["stored_reply"])
            return {"success": True, "reply": personal["reply"], "needs_human_followup": False,
                    "poll": False, "action": None, "personal": True}
        # "חבר את החנות" — an explicit ask always gets the one-click card,
        # decided by code (a model may judge the measurement enough and show
        # nothing). Staff viewing as the client never reach here (read-only).
        connect = {}
        try:
            connect = store_agent.connect_turn(client_id, message, persona)
        except Exception as e:
            print(f"[client-chat] store connect turn failed for client {client_id}: {type(e).__name__}")
        if connect:
            log_communication(client_id, "outbound", channel, connect["reply"])
            return {"success": True, "reply": connect["reply"], "needs_human_followup": False,
                    "poll": False, "action": connect.get("action")}
        # The obvious yes / stop for an open card (an explicit "approve" with ONE card
        # open, "stop" during a run): no model needed — the same decide() as the
        # button. Anything else is the model's reading (core/chat_approval).
        from core import agent_actions as _aa_fast, chat_approval
        fast = chat_approval.fast_turn(client_id, persona, message, background_tasks, _aa_fast._lang(client_id))
        if fast:
            chat_timing.flag("outcome", "card_fast_path")
            log_communication(client_id, "outbound", channel, fast["reply"])
            return {"success": True, "reply": fast["reply"], "needs_human_followup": False, "poll": False,
                    "action": fast.get("action"), "next_card": fast.get("next_card"),
                    # the productions this yes started / that already run: drawn in the producer's chat
                    "productions": fast.get("productions") or []}
    from core.cost_tracker import cost_action
    # A term the CLIENT used is theirs to hear back, plainly explained (governance §9)
    from core import client_speech
    client_speech.allow_from(message)
    client_speech.speak_for(client_id)                  # their own action words ("מכירות", not a generic label)
    while True:
        # Every LLM cost of this turn is labelled with it (core/cost_tracker);
        # an article draft started inside it relabels its own calls
        with cost_action(f"chat_{persona}"), chat_timing.stage("agent"):
            if persona == "general":
                result = answer_support_question(client_id, message,
                                                 help_connection=req.help_connection,
                                                 background_tasks=background_tasks)
            else:
                # Specialist path: structurally read-only — no web search, no
                # action functions reachable (support_agent enforces), except the
                # website persona's code-run article DRAFT (never publish) and the
                # same priced upgrade QUOTE the concierge builds
                result = answer_persona_question(client_id, persona, message,
                                                 background_tasks)
        # a message arrived while the model worked and nothing was set in
        # motion yet → ONE restart with everything combined (core/chat_turns)
        if turn is not None and turn.should_restart(result):
            message = turn.message
            continue
        break
    with chat_timing.stage("post"):
        # Vendor names never reach a client (core/vendor_tools) — except the
        # connection help for those very tools, which must name the vendor
        from core import agent_actions, vendor_tools
        if req.help_connection not in vendor_tools.TOOLS:
            result["reply"] = vendor_tools.scrub_vendor_names(result["reply"], agent_actions._lang(client_id))
        # No platform vocabulary, no expected result without its basis (core/client_speech,
        # governance §9): named, rewritten once by a model, then by the table; else not sent
        speech_lang = agent_actions._lang(client_id)
        try:
            result["reply"] = client_speech.enforce(
                result["reply"], speech_lang, rewrite=client_speech.model_rewriter(client_id, speech_lang),
                where=f"chat reply to client {client_id} ({persona})", alert=agent_actions._alert,
                agent=persona or "general")             # counted per agent: /admin/connections/
        except client_speech.Blocked as e:
            from core import chat_fallback
            agent_actions._alert(f"chat reply to client {client_id} ({persona}) BLOCKED — a fallback line was sent: {e}"[:600])
            result = {**result, "reply": chat_fallback.technical_reply(persona, speech_lang), "action": None,
                      "needs_human_followup": True}
        # Never a card that isn't there, never the same "it's on the card" line a
        # third time (core/chat_approval)
        from core import chat_approval
        lang = agent_actions._lang(client_id)
        guarded = ({} if result.get("no_card") else
                   chat_approval.claim_guard(client_id, persona, result["reply"], result.get("action"), lang))
        if guarded:
            result = {**result, **guarded}
        if result.get("action"):
            try:
                previous = [h.get("content") or "" for h in reversed(get_communications(client_id, limit=8, channel=channel))
                            if h.get("direction") == "outbound"]
            except Exception:
                previous = []
            result["reply"] = chat_approval.loop_guard(client_id, result["reply"], result["action"], previous, lang)
        # A place the reply names is one the client's screen really has, and the reply carries the way there
        # (core/destinations): the same text goes to the browser and to the stored thread
        from core import destinations
        placed = destinations.outbound(result["reply"], client_id, f"chat reply to client {client_id} ({persona})", lang)
        if not placed.strip():
            from core import chat_fallback
            placed = chat_fallback.technical_reply(persona, lang)
        result["reply"] = placed
        log_communication(client_id, "outbound", channel, result["reply"])
    # poll: work continues in the background (an article draft) and its
    # outcome will be posted into this persona's thread — the window
    # watches for it (appends only; never re-renders the input).
    # action: a confirmation card for a stored proposal (core/agent_actions)
    # — the window renders it under the reply; only its button runs it.
    return {"success": True, "reply": result["reply"],
            "needs_human_followup": result["needs_human_followup"],
            "poll": bool(result.get("poll")), "action": result.get("action"),
            # manager_opens: a specialist promised the account manager comes back with pricing — the page
            # watches the MAIN chat and shows his opening there when it lands (core/manager_initiative)
            "manager_opens": bool(result.get("manager_opens")),
            "next_card": result.get("next_card"), "productions": result.get("productions") or []}

@app.post("/api/client-chat/prewarm")
def client_chat_prewarm(request: Request):
    # The client focused a chat box / started typing: do the turn's context
    # reads NOW so the turn itself goes almost straight to the model
    # (core/chat_prewarm — same readers, no model, no write, 1 per 90 s).
    client_id = _require_session(request)
    from core import chat_prewarm
    return {"success": True, "data": chat_prewarm.run(client_id)}

@app.get("/api/client-chat/pace")
def client_chat_pace(request: Request, lang: str = "he"):
    # The measured "an answer like this usually takes about X" sentence for
    # the chat's long-wait line (core/task_eta). {} until there is history.
    _require_session(request)
    from core import task_eta
    return {"success": True, "data": task_eta.chat_pace(lang)}

@app.get("/api/client-chat/history")
def client_chat_history(request: Request, scope: str = "current", persona: str = "general"):
    # scope=current -> the active thread only (bounded by clients.chat_started_at,
    # set by the 'שיחה חדשה' action); scope=all -> full history for browsing.
    # persona selects WHICH conversation: the general concierge or one specialist,
    # each stored on its own channel (see support_agent.persona_channel).
    from agents.support_agent import PERSONAS, persona_channel
    client_id = _require_session(request)
    persona = (persona or "general").strip()
    if persona != "general" and persona not in PERSONAS:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_PERSONA"})
    channel = persona_channel(persona)
    history = list(reversed(get_communications(client_id, limit=200, channel=channel)))
    # The window opens at the later of 'new chat' and the daily 08:00 rollover
    # (core/chat_rollover) — nothing is deleted, earlier days stay browsable
    from core import chat_rollover
    window = chat_rollover.window(client_id, channel, get_client(client_id).get("chat_started_at"))
    boundary = window["start"]
    current = ([h for h in history if (h.get("created_at") or "") >= boundary]
               if boundary else history)
    if _simulating_new(request):
        history, current = [], []      # day one: an empty chat (core/new_client_view)
    return {
        "success": True,
        "history": history if scope == "all" else current,
        "chat_started_at": boundary,
        "has_previous": len(history) > len(current),
        # The dashboard shows ONE quiet line ("יום חדש, הכול שמור") — never a reset message
        "rolled_over": window["rolled_over"],
    }

@app.get("/api/client-chat/unread")
def client_chat_unread(request: Request):  # plain `def`: blocking Supabase read
    # Newest OUTBOUND message per persona thread. Agents post proactively into
    # their own thread (media_agent's niche examples, ...) and the client is not
    # watching five windows — the dashboard compares these against a locally
    # stored "seen" stamp to decide where to show a dot. Read-only, no state
    # here: a per-client read marker would be a schema change for a UI hint.
    from agents.support_agent import PERSONAS, persona_channel
    client_id = _require_session(request)
    latest = {}
    for row in get_communications(client_id, limit=200):
        if row.get("direction") != "outbound":
            continue
        channel, created = row.get("channel") or "", row.get("created_at") or ""
        if created > latest.get(channel, ""):
            latest[channel] = created
    data = {persona: latest.get(persona_channel(persona), "")
            for persona in ["general"] + list(PERSONAS)}
    return {"success": True, "data": data}

@app.post("/api/client-chat/new")
async def client_chat_new(request: Request):
    # Start a fresh conversation thread; past messages stay browsable via
    # history?scope=all. Requires clients.chat_started_at (timestamptz) column.
    client_id = _require_session(request)
    db.table("clients").update(
        {"chat_started_at": datetime.now(timezone.utc).isoformat()}
    ).eq("id", client_id).execute()
    return {"success": True}

# ─── Package upgrade + billing (client-facing, session-gated) ────────────────

def _client_subscription_info(client_id: int) -> dict:
    """monthly_fee + subscription_id from the newest checkout activity row -
    the same derivation /api/dashboard uses (no dedicated billing table yet).
    A subscription_cancelled row (closure/transfer/webhook) newer than the
    checkout row means there is no live subscription anymore - stop there, so
    billing/upgrade flows never operate on a dead subscription."""
    for entry in get_activity(client_id, limit=100):
        if entry.get("agent_name") == "paypal_service" and entry.get("action_type") == "subscription_cancelled":
            break
        if entry.get("agent_name") == "paypal_service" and entry.get("action_type") == "subscription_created":
            details = entry.get("details") or {}
            return {
                "monthly_fee": details.get("monthly_management_total") or 0,
                "setup_fee": details.get("setup_fee_total") or 0,
                "subscription_id": (entry.get("result") or {}).get("subscription_id"),
                "checkout_at": entry.get("created_at"),
            }
    return {"monthly_fee": 0, "setup_fee": 0, "subscription_id": None, "checkout_at": None}

def _client_has_avatar_tier(client_id: int) -> bool:
    """Guard against double-selling the avatar add-on. FAILS CLOSED: if the
    read errors, we act as if a tier exists (don't offer) — the risk of
    hiding the option for one panel-load beats the risk of double-billing."""
    try:
        from agents.avatar_agent import get_monthly_usage
        return bool(get_monthly_usage(client_id).get("tier"))
    except Exception as e:
        print(f"[upgrade-options] client {client_id}: avatar tier read failed ({e}) - not offering avatar")
        return True

def _client_has_youtube_addon(client_id: int) -> bool:
    """Guard against double-selling the standalone YouTube add-on. A
    'youtube_content_agent / addon_activated' row is written on a confirmed
    purchase (see /api/upgrade-success); this is a TARGETED query for it (not a
    recent-activity scan, which could age the row out and re-offer to a busy
    client). FAILS CLOSED: a read error is treated as 'already has it', hiding
    the option for one load rather than risking a double-sell — same stance as
    _client_has_avatar_tier."""
    try:
        rows = (db.table("client_activity").select("id")
                .eq("client_id", client_id)
                .eq("agent_name", "youtube_content_agent")
                .eq("action_type", "addon_activated")
                .limit(1).execute().data or [])
        return bool(rows)
    except Exception as e:
        print(f"[upgrade-options] client {client_id}: youtube addon read failed ({e}) - not offering")
        return True

@app.get("/api/client/upgrade-options")
def client_upgrade_options(request: Request):
    from agents.onboarding_agent import (get_avatar_upgrade_tiers, get_upgrade_addons,
                                          get_upgrade_tiers, get_youtube_standalone_addon)
    client_id = _require_session(request)
    client = get_client(client_id)
    sub = _client_subscription_info(client_id)
    if not sub["subscription_id"]:
        return {"success": True, "data": {"available": False, "reason": "אין מנוי פעיל לשדרוג"}}
    tiers = [t for t in get_upgrade_tiers() if t["monthly_fee"] > sub["monthly_fee"]]
    # Avatar add-on: exact deterministic pricing -> directly billable like the
    # ladder (additive: current fee + tier). Offered only while no avatar tier
    # is assigned yet — double-buy guard.
    if not _client_has_avatar_tier(client_id):
        tiers += get_avatar_upgrade_tiers(sub["monthly_fee"])
    # Standalone "YouTube alone" add-on: exact +50/mo, directly billable like the
    # avatar tiers (additive), offered until the client already has it.
    if not _client_has_youtube_addon(client_id):
        tiers.append(get_youtube_standalone_addon(sub["monthly_fee"]))
    # addons: PRICING-derived at call time (new site/SEO/automation) — scope-
    # dependent pricing, so priced via the in-chat proposal brain instead
    addons = get_upgrade_addons()
    return {"success": True, "data": {
        "available": bool(tiers) or bool(addons),
        "current": {"package": client.get("package", ""), "monthly_fee": sub["monthly_fee"]},
        "tiers": tiers,
        "addons": addons,
    }}

class UpgradeRequest(BaseModel):
    tier_id: str

@app.post("/api/client/upgrade")
def client_upgrade(req: UpgradeRequest, request: Request):
    from agents.onboarding_agent import get_avatar_upgrade_tiers, get_upgrade_tiers
    client_id = _require_session(request)
    sub = _client_subscription_info(client_id)
    if not sub["subscription_id"]:
        raise HTTPException(status_code=400, detail={"code": "ERR_NO_ACTIVE_SUBSCRIPTION"})

    # Avatar + YouTube-standalone add-ons are computed per client (additive to
    # the CURRENT fee) — always recomputed server-side here, never trusted from
    # the panel.
    if req.tier_id.startswith("avatar_"):
        if _client_has_avatar_tier(client_id):
            raise HTTPException(status_code=400, detail={"code": "ERR_TIER_UNAVAILABLE"})
        candidates = get_avatar_upgrade_tiers(sub["monthly_fee"])
    elif req.tier_id == "youtube_standalone":
        if _client_has_youtube_addon(client_id):
            raise HTTPException(status_code=400, detail={"code": "ERR_TIER_UNAVAILABLE"})
        from agents.onboarding_agent import get_youtube_standalone_addon
        candidates = [get_youtube_standalone_addon(sub["monthly_fee"])]
    else:
        candidates = get_upgrade_tiers()
    tier = next((t for t in candidates if t["id"] == req.tier_id), None)
    if not tier or tier["monthly_fee"] <= sub["monthly_fee"]:
        raise HTTPException(status_code=400, detail={"code": "ERR_TIER_UNAVAILABLE"})

    try:
        # The upgraded plan must live under the same PayPal product as the
        # original - recover the product through the live subscription, since
        # checkout never stored the product id
        current_plan_id = get_subscription_status(sub["subscription_id"]).get("plan_id")
        product_id = get_plan(current_plan_id).get("product_id")
        new_plan_id = create_plan(product_id, f"uallak ניהול חודשי — {tier['name']}", tier["monthly_fee"])

        public_url = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com")
        revision = revise_subscription_plan(
            sub["subscription_id"], new_plan_id,
            return_url=(f"{public_url}/api/upgrade-success?client_id={client_id}"
                        f"&subscription_id={sub['subscription_id']}&plan_id={new_plan_id}&tier_id={tier['id']}"),
            cancel_url=f"{public_url}/dashboard/",
        )
        if not revision.get("approve_url"):
            raise RuntimeError("PayPal revision returned no approve link")

        log_activity(client_id, "paypal_service", "upgrade_requested",
                     {"tier_id": tier["id"], "tier_name": tier["name"],
                      "monthly_fee": tier["monthly_fee"], "new_plan_id": new_plan_id},
                     {"subscription_id": sub["subscription_id"]})
        return {"success": True, "approve_url": revision["approve_url"]}
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail={"code": "ERR_UPGRADE_FAILED"})

@app.get("/api/upgrade-success")
def upgrade_success(client_id: int, subscription_id: str = "", plan_id: str = "", tier_id: str = ""):
    from agents.onboarding_agent import get_upgrade_tiers
    try:
        # Unauthenticated redirect from PayPal - only act if PayPal itself
        # confirms the subscription now sits on the plan we created
        if not (subscription_id and plan_id):
            return RedirectResponse(url="/dashboard/?upgrade=pending")
        live = get_subscription_status(subscription_id)
        if live.get("plan_id") != plan_id or live.get("status") != "ACTIVE":
            print(f"[upgrade_success] client {client_id}: live plan {live.get('plan_id')} != expected {plan_id}")
            return RedirectResponse(url="/dashboard/?upgrade=pending")

        if tier_id.startswith("avatar_"):
            # Recompute with the same basis the POST used — the old fee row is
            # still the newest subscription_created at this point
            from agents.onboarding_agent import get_avatar_upgrade_tiers
            sub_now = _client_subscription_info(client_id)
            tier = next((t for t in get_avatar_upgrade_tiers(sub_now["monthly_fee"])
                         if t["id"] == tier_id), None)
        elif tier_id == "youtube_standalone":
            from agents.onboarding_agent import get_youtube_standalone_addon
            sub_now = _client_subscription_info(client_id)
            tier = get_youtube_standalone_addon(sub_now["monthly_fee"])
        else:
            tier = next((t for t in get_upgrade_tiers() if t["id"] == tier_id), None)
        if tier:
            if tier_id.startswith("avatar_"):
                # Avatar ADDS to the package, never replaces its name — and the
                # tier assignment avatar_agent's generation gates need is
                # deterministic bookkeeping, safe to auto-run on payment
                client_row = get_client(client_id)
                current_package = client_row.get("package") or ""
                package_name = f"{current_package} + {tier['name']}" if current_package else tier["name"]
                from agents.avatar_agent import set_tier
                set_tier(client_id, tier["avatar_tier_id"])
                # One-time setup fee: auto-invoiced via the SAME create_invoice
                # mechanism checkout already uses for the original setup fee —
                # a plan revision can't charge it, but an invoice collects it
                # without a manual step. NOTE the honest limit: an invoice is a
                # payment REQUEST the client pays from their email, not an
                # instant charge — identical to how the checkout setup fee
                # already works (accepted house mechanism), so avatar reaches
                # parity, not beyond it. Non-fatal: an invoice failure never
                # breaks the upgrade itself (same idiom as checkout).
                invoice_note = ""
                try:
                    invoice = create_invoice(
                        client_id=client_id,
                        amount=tier["setup_fee_addition"],
                        description=f"uallak — דמי הקמה אווטאר דיגיטלי ({tier['name']})",
                        client_name=client_row.get("name", ""),
                        client_email=client_row.get("email", ""),
                        address=client_row.get("address", ""),
                        business_name=client_row.get("business_name", ""),
                        business_tax_id=client_row.get("business_tax_id", ""),
                    )
                    log_activity(client_id, "paypal_service", "invoice_sent",
                                 {"setup_fee": tier["setup_fee_addition"], "reason": "avatar_addon"},
                                 invoice)
                    invoice_note = (f"Setup-fee invoice ({tier['setup_fee_addition']} ILS) auto-sent "
                                    f"({invoice.get('invoice_number', '')}) — follow up only if it "
                                    "goes unpaid (PayPal dashboard shows status).")
                except Exception as invoice_err:
                    log_activity(client_id, "paypal_service", "invoice_failed",
                                 {"error": str(invoice_err), "reason": "avatar_addon"}, {})
                    invoice_note = (f"Setup-fee invoice FAILED to send ({invoice_err}) — collect the "
                                    f"{tier['setup_fee_addition']} ILS manually.")
                from core.agent_base import agent_alert as _alert
                _alert("support_agent", [
                    f"client {client_id} self-purchased the avatar add-on ({tier['name']}, "
                    f"+{tier['addon_monthly']} ILS/mo — recurring now billing via PayPal). "
                    f"{invoice_note} "
                    "REMAINING MANUAL STEP: walk them through presenter onboarding — the Higgsfield "
                    "card (+ likeness consent), one photo in the chat, a voice recording. Tier is "
                    "already assigned. (The presenter is internal-test-only until "
                    "PRESENTER_VIDEO_ALL_CLIENTS is on.)"])
            elif tier_id == "youtube_standalone":
                # Additive add-on: appends to the package name (never replaces),
                # same as avatar. The 'addon_activated' row is what
                # _client_has_youtube_addon reads to stop re-offering it.
                client_row = get_client(client_id)
                current_package = client_row.get("package") or ""
                package_name = f"{current_package} + {tier['name']}" if current_package else tier["name"]
                log_activity(client_id, "youtube_content_agent", "addon_activated",
                             {"addon_monthly": tier["addon_monthly"]},
                             {"subscription_id": subscription_id})
                from core.agent_base import agent_alert as _alert
                _alert("support_agent", [
                    f"client {client_id} self-purchased the standalone YouTube add-on "
                    f"(+{tier['addon_monthly']} ILS/mo, recurring via PayPal). REMAINING MANUAL "
                    "STEP: if their YouTube channel isn't connected yet, point them to the "
                    "Connect flow; the youtube_content_agent handles uploads once connected."])
            else:
                package_name = tier["name"]
            update_client_package(client_id, package_name)
            # Logged as subscription_created so the fee derivations (dashboard
            # + admin MRR) pick up the new amount - they read the newest row
            # ...and the row says WHICH SERVICES it adds: the package every gate reads is the purchase plus its
            # upgrades (core/package_services). Without this the client pays for a service the system refuses.
            from core import package_services
            added = package_services.tier_services(tier_id)
            if not added:
                from core.agent_base import agent_alert as _unmapped
                _unmapped("package_services", [
                    f"client {client_id} paid for the upgrade \"{tier_id}\" and that tier has no services mapping "
                    "(core/package_services.TIER_GRANTS) - the package gates do NOT know about it. Add the services "
                    "on the client's card in admin (services in the package) and add the tier to the mapping."])
            log_activity(client_id, "paypal_service", "subscription_created",
                         {"package_name": package_name, "monthly_management_total": tier["monthly_fee"],
                          "setup_fee_total": tier["setup_fee_addition"], "upgrade": True,
                          "tier_id": tier_id, "services": added},
                         {"subscription_id": subscription_id})
        return RedirectResponse(url="/dashboard/?upgrade=success")
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?upgrade=error")

@app.get("/api/client/billing")
def client_billing(request: Request):
    client_id = _require_session(request)
    client = get_client(client_id)
    sub = _client_subscription_info(client_id)

    transactions, next_billing, stored = None, None, None
    if sub["subscription_id"]:
        # The same stored read the home page uses (one read serves both), and the charges beside it
        status = _stored_subscription(sub["subscription_id"])
        start = sub["checkout_at"] or (datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
        charges = _stored_transactions(sub["subscription_id"], start)
        next_billing = (status.get("value") or {}).get("next_billing_time")
        # None = the charges were not read (said so on the page); [] = read, and there are none
        transactions = charges.get("value") if charges.get("state") != "not_measured" else None
        stored = _stored_meta(status, charges)
    else:
        transactions = []

    return {"success": True, "data": {
        "package": client.get("package", ""),
        "monthly_fee": sub["monthly_fee"],
        "setup_fee": sub["setup_fee"],
        # The setup fee rides PayPal's native payment_preferences.setup_fee on the
        # plan (setup_fee_failure_action=CANCEL) - it's charged in the same approval
        # as the first payment, so once the subscription is live (client status
        # flips to "active" in _mark_paid_and_notify) the setup fee was collected too.
        "setup_fee_charged": bool(sub["setup_fee"]) and client.get("status") == "active",
        "next_billing": next_billing,
        "transactions": transactions,
        "stored": stored,
    }}

# ─── First-login interview + login moments + journey (2026-08-02) ────────────

class InterviewTurnRequest(BaseModel):
    message: str = ""      # empty = the opening turn
    language: str = "he"   # the client's chosen UI language
    resume: bool = False   # the client clicked the task (a page that merely loaded sends False)

@app.post("/api/client/interview")
def client_interview_turn(req: InterviewTurnRequest, request: Request):
    # The first-login conversation that replaced the static tour. Plain `def`:
    # one blocking LLM call per turn.
    client_id = _require_session(request)
    from agents.interview_agent import start_or_continue
    result = start_or_continue(client_id, req.message, req.language, resume=bool(req.resume))
    if not result.get("success"):
        # The deep interview waits for every required connection — the UI shows
        # the walkthrough instead of an error.
        raise HTTPException(status_code=409,
                            detail={"code": result.get("code", "ERR_INTERVIEW_NOT_READY")})
    return {"success": True, "data": result}

@app.get("/api/client/interview/state")
def client_interview_state(request: Request):
    client_id = _require_session(request)
    from agents.interview_agent import captured_facts, readiness
    facts = captured_facts(client_id)
    state = readiness(client_id)
    data = {"completed": state["completed"], "ready": state["ready"],
            "connection_status": state["connection_status"],
            "competitors_captured": len(facts.get("competitors") or [])}
    if _simulating_new(request):
        from core import new_client_view
        data = new_client_view.interview(dict(data, connection_status=new_client_view.status(state["connection_status"])))
    return {"success": True, "data": data}

@app.get("/api/client/connection-checklist")
def client_connection_checklist(request: Request):
    """The ordered, package-derived connection walkthrough — one next step at a
    time. `resolved: false` means we could not read the purchased package; the
    UI must say so rather than implying nothing is required."""
    client_id = _require_session(request)
    from core import client_journey
    try:
        status = client_journey.connection_status(client_id)
        if _simulating_new(request):
            from core import new_client_view
            return {"success": True, "data": {**new_client_view.status(status), "completed_at": "",
                                              "newly_completed": False}}
        # Stamp the 90-day clock start the first time the last step lands.
        # Idempotent and a no-op unless the checklist is resolved AND complete.
        completion = client_journey.note_connections_complete(client_id)
        return {"success": True, "data": {**status,
                                          "completed_at": completion.get("at", ""),
                                          "newly_completed": completion.get("newly_completed", False)}}
    except Exception as e:
        print(f"[connections] client {client_id}: {e}")
        raise HTTPException(status_code=503, detail={"code": "ERR_CHECKLIST_UNAVAILABLE"})

class ConnectionNudgeRequest(BaseModel):
    language: str = "he"

@app.post("/api/client/connection-nudge")
def client_connection_nudge(req: ConnectionNudgeRequest, request: Request):
    # The first-login urgency message, naming the client's REAL next step.
    # Returns an empty message when nothing is missing or they were already
    # nudged today. Plain `def`: one blocking LLM call.
    client_id = _require_session(request)
    from agents.interview_agent import connection_nudge
    return {"success": True, "data": connection_nudge(client_id, req.language)}

class LoginMomentRequest(BaseModel):
    language: str = "he"

@app.post("/api/client/login-moment")
def client_login_moment(req: LoginMomentRequest, request: Request):
    # Fired once per day when the client opens the dashboard. An empty message
    # is a normal, frequent outcome — nothing was worth saying. Plain `def`:
    # may make one blocking LLM call.
    client_id = _require_session(request)
    from agents.engagement_agent import run_login_moment
    return {"success": True, "data": run_login_moment(client_id, req.language)}

class FeatureAnnouncementRequest(BaseModel):
    language: str = "he"

@app.post("/api/client/feature-announcement")
def client_feature_announcement(req: FeatureAnnouncementRequest, request: Request):
    # The second login trigger: at most ONE pending, relevant, not-yet-told
    # feature announcement, delivered into the owning persona's chat thread.
    # An empty message is the normal outcome. Plain `def`: may make one
    # blocking LLM call.
    client_id = _require_session(request)
    from agents.engagement_agent import run_feature_announcement
    return {"success": True, "data": run_feature_announcement(client_id, req.language)}

class ClientFeedbackRequest(BaseModel):
    message: str = ""
    rating: int = None     # 1-5, optional — never inferred from the text
    source: str = "weekly_checkin"

@app.post("/api/client/feedback")
def client_feedback_submit(req: ClientFeedbackRequest, request: Request):
    client_id = _require_session(request)
    from agents.engagement_agent import store_feedback
    result = store_feedback(client_id, req.message, req.rating, req.source)
    if not result.get("success"):
        raise HTTPException(status_code=503, detail={"code": "ERR_FEEDBACK_UNAVAILABLE"})
    return {"success": True, "data": result}

@app.get("/api/client/journey")
def client_journey_view(request: Request):
    # The progress timeline. Every milestone is DERIVED from rows that already
    # exist — see core/client_journey.py on why there is no milestones table.
    client_id = _require_session(request)
    from core import client_journey
    try:
        data = client_journey.journey(client_id)
        if _simulating_new(request):
            from core import new_client_view
            data = new_client_view.journey(data)
        return {"success": True, "data": data}
    except Exception as e:
        print(f"[journey] client {client_id}: {e}")
        raise HTTPException(status_code=503, detail={"code": "ERR_JOURNEY_UNAVAILABLE"})

@app.get("/api/admin/feedback", dependencies=_admin_only)
def admin_list_feedback(only_unreviewed: bool = False, limit: int = 100):
    from agents.engagement_agent import list_feedback
    return {"success": True, "data": list_feedback(limit, only_unreviewed)}

@app.post("/api/admin/feedback/{feedback_id}/reviewed", dependencies=_admin_only)
def admin_mark_feedback_reviewed(feedback_id: int):
    from agents.engagement_agent import mark_feedback_reviewed
    return {"success": True, "data": mark_feedback_reviewed(feedback_id)}

@app.post("/api/client/tour-completed")
def client_tour_completed(request: Request):
    client_id = _require_session(request)
    log_activity(client_id, "dashboard", "welcome_tour_completed", {}, {})
    return {"success": True}

@app.post("/api/logout")
async def client_logout(response: Response):
    response.delete_cookie("session", path="/")
    return {"success": True}

# ─── Platform disconnect (client-facing) ─────────────────────────────────────

# UI platform -> the client_accounts rows that platform's connect flow created.
# One Meta consent stores up to three rows (ad account, Page, Instagram), and
# they all die together - the revoke kills the single underlying grant.
_DISCONNECT_GROUPS = {
    "google_ads": ["google_ads"],
    "meta": ["meta_ads", "meta_page", "meta_instagram", "meta_pending"],
    "tiktok": ["tiktok"],
    "youtube": ["youtube", "youtube_pending"],
    "gtm": ["google_tagmanager"],
    "merchant_center": ["merchant_center", "merchant_center_pending"],
    "wordpress": ["wordpress"],
    "higgsfield": ["higgsfield"],
    # Each creative tool on its own (core/vendor_tools): disconnecting one
    # never touches another. Like wordpress/higgsfield, the keys live on the
    # client's own accounts and are revocable there - deleting our copy is
    # our half.
    "heygen": ["heygen"],
    "elevenlabs": ["elevenlabs"],
    # LEGACY group, kept only so an old dashboard tab still works; the
    # current dashboard disconnects each tool separately
    "avatar": ["heygen", "elevenlabs"],
    # Google verification round 2 (flags off by default)
    "gmail": ["gmail_send"],
    "search_console": ["search_console"],
    "analytics": ["google_analytics"],
    # The client's OWN Drive (drive.file): disconnecting revokes our grant;
    # the uallak folder and its files stay theirs, in their Drive
    "google_drive": ["google_drive_file"],
    # Keys the client created in their own CRM / automation accounts
    # (core/ownership): disconnecting deletes our copy, nothing at the vendor
    "crm": ["crm"],
    "manychat": ["manychat"],
    # Retired vendor: no longer offered, but an existing row stays
    # disconnectable by its owner (automation_service.RETIRED_VENDORS)
    "make": ["make"],
}

# Groups whose grant can be revoked at the provider; every other group's
# disconnect is deleting our stored copy (see the notes in _revoke_grant)
_REVOCABLE_GROUPS = ("google_ads", "gtm", "youtube", "merchant_center", "meta", "gmail", "search_console",
                     "analytics", "google_drive", "wordpress")

def _revoke_wordpress_password(rows: list, secret: str):
    """Delete OUR Application Password on the client's site — the one we
    authenticate with, found by introspecting it. Nothing else on the site
    is touched (no other password, user, post or page). True = deleted,
    False = not confirmed (site down, WP < 5.7), None = nothing stored."""
    row = next((r for r in rows if r.get("platform") == "wordpress"), None)
    if not row or ":" not in (secret or ""):
        return None
    from core import wordpress_service
    site_url = row.get("account_id") or ""
    username, password = secret.split(":", 1)
    try:
        uuid = (wordpress_service.introspect_application_password(site_url, username, password) or {}).get("uuid")
        if not uuid:
            return False
        wordpress_service.delete_application_password(site_url, username, password, uuid)
        return True
    except Exception as e:
        print(f"[disconnect] wordpress password not deleted on the site: {type(e).__name__}")
        return False

def _revoke_grant(client_id: int, platform: str, rows: list = None):
    """Revoke our access at the provider for ONE disconnect group. Never
    deletes a row. True = revoked (or already dead), False = not confirmed,
    None = nothing to revoke remotely. `rows`: the client's accounts in this
    group (read here when not given)."""
    from core.secrets_vault import get_client_secret
    if platform not in _REVOCABLE_GROUPS:
        return None
    if rows is None:
        rows = [a for a in get_accounts(client_id) if a.get("platform") in _DISCONNECT_GROUPS[platform]]
    # The token is decrypted only here, for the revoke call itself
    tokens = {r.get("platform"): get_client_secret(client_id, r.get("platform"), any_status=True)
              for r in rows if r.get("has_secret")}

    revoked = None
    if platform in ("google_ads", "gtm", "youtube", "merchant_center", "gmail", "search_console",
                    "analytics", "google_drive"):
        # Same Google OAuth infrastructure — revoking the refresh token kills
        # the grant regardless of which scopes it carried. Every token must
        # be confirmed, not just the last one tried.
        for token in tokens.values():
            if token:
                ok = google_ads_service.revoke_token(token)
                revoked = ok if revoked is None else (revoked and ok)
    elif platform == "meta":
        # Any of the group's tokens traces back to the same user grant; prefer
        # the user token on the meta_ads row, fall back to whatever exists
        token = tokens.get("meta_ads") or next((t for t in tokens.values() if t), "")
        if token:
            revoked = meta_service.revoke_permissions(token)
    elif platform == "wordpress":
        # Our Application Password is deleted ON the site (core/ownership:
        # leaving removes our access everywhere); the client can also delete
        # it in their own wp-admin, and deleting our stored copy follows.
        revoked = _revoke_wordpress_password(rows, tokens.get("wordpress"))
    # higgsfield: the API key lives on the client's own
    # Higgsfield account; they can revoke it themselves at
    # cloud.higgsfield.ai/api-keys, and deleting our stored copy is our half.
    return revoked

def _disconnect_platform(client_id: int, platform: str) -> dict:
    """Revoke our access at the provider (best-effort - the grant may already
    be dead) and DELETE the stored client_accounts rows. Only OUR access is
    removed; the client's ad accounts / Pages / site are never touched."""
    rows = [a for a in get_accounts(client_id) if a.get("platform") in _DISCONNECT_GROUPS[platform]]
    revoked = _revoke_grant(client_id, platform, rows)

    removed = remove_accounts(client_id, _DISCONNECT_GROUPS[platform])

    # Drop stale in-memory caches so a reconnect doesn't serve the old account's data
    from agents import google_ads_agent, meta_ads_agent, website_agent
    from core import gtm_connection
    gtm_connection.forget(client_id)
    google_ads_agent._perf_cache.pop(client_id, None)
    meta_ads_agent._perf_cache.pop(client_id, None)
    website_agent._overview_cache.pop(client_id, None)
    if platform == "search_console":
        from core import rank_tracking
        for provider in rank_tracking.PROVIDERS:
            if provider.id == "search_console":
                provider.forget(client_id)
    if platform == "analytics":
        from core import site_traffic
        site_traffic.forget(client_id)
    if platform in ("search_console", "analytics", "google_ads"):
        # Privacy policy section 8: the stored pre-scan holds search terms, traffic figures and the ad spend; it
        # goes with any of the three connections (the next characterization reads what is still connected)
        from core import prescan
        prescan.forget(client_id)
    # The Performance page's last-shown figures (core/stored_read, this instance's memory) are the old account's
    from core import stored_read
    stored_read.forget(f"performance:{int(client_id)}")
    if platform == "google_drive":
        # Files stay in the client's Drive; we stop writing there. New files
        # go to our Shared Drive again (core/drive_storage)
        from core import drive_storage
        drive_storage.forget(client_id)

    return {"removed": removed, "revoked": revoked}

class DisconnectRequest(BaseModel):
    platform: str  # google_ads | meta | wordpress

@app.post("/api/client/disconnect")
def client_disconnect(req: DisconnectRequest, request: Request):
    # Plain `def`: the revoke is a blocking HTTP call to the provider
    client_id = _require_session(request)
    if req.platform not in _DISCONNECT_GROUPS:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_PLATFORM"})
    result = _disconnect_platform(client_id, req.platform)
    if not result["removed"]:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_CONNECTED"})
    log_activity(client_id, "client_agent", "account_disconnected",
                 {"platform": req.platform, "revoked": result["revoked"]}, {})
    return {"success": True, "data": result}

# ─── External cost transparency (client-facing) ──────────────────────────────

@app.get("/api/client/external-costs")
def client_external_costs(request: Request):
    """What the client pays external platforms/tools DIRECTLY (their own
    card, never through us) - the transparency every proposal's honest_note
    promises. Delegates to budget_agent, which is the single place this
    cross-agent aggregation now lives (ad spend via get_campaign_performance,
    plus Higgsfield/HeyGen/ElevenLabs/SEO-tool visibility, each honestly
    labeled hard/estimate/unknown - see the budget skill). Plain `def`:
    blocking calls to the ad APIs."""
    client_id = _require_session(request)
    from agents.budget_agent import get_client_facing_costs
    return {"success": True, "data": get_client_facing_costs(client_id)}

# ─── Data export + closure / transfer protocols (client-facing) ──────────────

def _collect_campaign_performance(client_id: int) -> dict:
    """Last-30-days snapshot per connected ad platform (never raises - the
    agents' getters return error dicts instead)."""
    performance = {}
    connected = {a.get("platform") for a in get_accounts(client_id) if a.get("status") == "active"}
    if "google_ads" in connected:
        from agents.google_ads_agent import get_campaign_performance as google_perf
        performance["google_ads"] = google_perf(client_id)
    if "meta_ads" in connected:
        from agents.meta_ads_agent import get_campaign_performance as meta_perf
        performance["meta_ads"] = meta_perf(client_id)
    return performance

def _build_client_export(client_id: int, performance_override: dict = None) -> dict:
    """Everything we hold about the client, as one JSON-able dict. Three
    consumers: the client's own download (/api/client/data-export), the
    attachment on the closure/transfer confirmation email, and the Google
    Drive archive that replaces the live DB rows after offboarding.

    performance_override: the offboarding flow snapshots campaign performance
    BEFORE disconnecting the platforms and passes it in here - by the time the
    export is built the accounts are already gone."""
    client = get_client(client_id)

    # Billing info comes straight from the newest checkout activity row -
    # deliberately NOT _client_subscription_info, whose cancel-sentinel exists
    # for live flows: the archive must keep billing history even (especially)
    # when the subscription was cancelled moments ago.
    sub = {"monthly_fee": 0, "setup_fee": 0, "subscription_id": None, "checkout_at": None}
    subscription_cancelled = False
    for entry in get_activity(client_id, limit=200):
        if entry.get("agent_name") != "paypal_service":
            continue
        if entry.get("action_type") == "subscription_cancelled":
            subscription_cancelled = True
        elif entry.get("action_type") == "subscription_created":
            details = entry.get("details") or {}
            sub = {"monthly_fee": details.get("monthly_management_total") or 0,
                   "setup_fee": details.get("setup_fee_total") or 0,
                   "subscription_id": (entry.get("result") or {}).get("subscription_id"),
                   "checkout_at": entry.get("created_at")}
            break

    transactions = []
    if sub["subscription_id"]:
        try:
            # PayPal keeps a cancelled subscription's transaction history readable
            start = sub["checkout_at"] or (datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
            transactions = list_subscription_transactions(
                sub["subscription_id"], start, datetime.now(timezone.utc).isoformat())
        except Exception as e:
            print(f"[data_export] transactions fetch failed for client {client_id}: {e}")

    performance = (performance_override if performance_override is not None
                   else _collect_campaign_performance(client_id))

    export = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "client": {k: client.get(k) for k in
                   ("id", "name", "email", "phone", "package", "status", "created_at",
                    "address", "business_name", "business_tax_id")},
        "subscription": {"monthly_fee": sub["monthly_fee"], "setup_fee": sub["setup_fee"],
                          "subscription_id": sub["subscription_id"],
                          "cancelled": subscription_cancelled},
        "transactions": transactions,
        # platform + account id only - stored credentials are never exported
        "connections": [{"platform": a.get("platform"), "account_id": a.get("account_id"),
                          "status": a.get("status")} for a in get_accounts(client_id)],
        "campaign_performance_last_30_days": performance,
        "activity": get_activity(client_id, limit=500),
        "communications": get_communications(client_id, limit=500),
    }

    # The client's OWN leads - people who approached THEIR business. The
    # offboarding purge deletes these rows, so the export has to carry them or
    # a leaving client loses their customers' contact details. Never fatal:
    # the table may not exist yet (migration not run), and a missing leads
    # block must not sink the archive that everything else depends on.
    try:
        export["my_leads"] = client_leads_service.list_leads(client_id, limit=1000)
    except Exception as e:
        print(f"[data_export] client_leads unavailable for client {client_id}: {e}")
        export["my_leads"] = []
    # Everything produced for the client - his, and it goes with him (terms s9; core/media_export)
    from core import media_export
    export["media_made_for_you"] = {"folder": media_export.folder_link(client_id),
                                    "files": media_export.for_the_archive(client_id)}

    return export

@app.get("/api/client/data-export")
def client_data_export(request: Request):
    # Plain `def`: hits PayPal + both ad platforms
    client_id = _require_session(request)
    export = _build_client_export(client_id)
    return Response(
        content=json.dumps(export, ensure_ascii=False, indent=2, default=str),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="uallak-export-{client_id}.json"'},
    )

# Live tables that get purged once the Drive archive is verified durable.
# client_accounts is normally already empty (the disconnect step deletes it) -
# it's listed anyway as a catch-all for stray rows from platforms outside the
# disconnect groups. Not purged here: leads (pre-client sales funnel records).
# The client's alerts and weekly_reports entries are removed earlier in the
# run by google_data_purge.end_of_client, together with every Google-bearing
# live row, so none of that depends on the archive succeeding.
_ARCHIVE_PURGE_TABLES = ("client_accounts", "client_agents", "client_activity",
                          "client_communications", "client_suggestions",
                          "client_costs", "login_codes", "client_leads")

def _archive_and_purge_client(client_id: int, client: dict, export_json: str) -> dict:
    """Retention model (business decision, 2026-07): the Drive archive - one
    subfolder per client under DRIVE_ARCHIVE_FOLDER_ID - is the long-term
    record for offboarded clients; the live DB keeps only a PII-stripped
    tombstone row. Purge runs ONLY after Drive confirms a non-empty file:
    if the archive can't be written, the records stay put and an alert asks
    for a manual retry (POST /api/admin/clients/{id}/archive)."""
    if not drive_service.is_configured():
        alert("client_offboarding", [
            f"client {client_id}: Drive archive NOT configured (GOOGLE_SERVICE_ACCOUNT_JSON / "
            f"DRIVE_ARCHIVE_FOLDER_ID missing) - records retained in DB. After setup, run "
            f"POST /api/admin/clients/{client_id}/archive to archive + purge."])
        return {"archived": False, "purged": False, "reason": "drive_not_configured"}

    try:
        folder_name = f"client-{client_id} — {(client.get('name') or 'unnamed').strip()}"
        folder_id = drive_service.ensure_folder(folder_name, drive_service.archive_root_folder_id())
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S")
        uploaded = drive_service.upload_json(
            folder_id, f"uallak-export-{client_id}-{stamp}.json", export_json)
        if not uploaded.get("id") or int(uploaded.get("size") or 0) <= 0:
            raise RuntimeError(f"Drive did not confirm a durable file: {uploaded}")
    except Exception as e:
        alert("client_offboarding", [
            f"client {client_id}: Drive archive FAILED ({e}) - records retained in DB. "
            f"Retry with POST /api/admin/clients/{client_id}/archive."])
        return {"archived": False, "purged": False, "reason": str(e)}

    purge_errors = []
    for table in _ARCHIVE_PURGE_TABLES:
        try:
            db.table(table).delete().eq("client_id", client_id).execute()
        except Exception as e:
            purge_errors.append(f"{table}: {e}")
    try:
        # Johnny's Control Room conversations about this client. Outside the
        # loop above: before migrations/2026-10-13-admin-agent-chat.sql runs
        # the table doesn't exist, and that must not read as a failed purge.
        db.table("admin_agent_chat").delete().eq("client_id", client_id).execute()
    except Exception as e:
        print(f"[offboarding] admin_agent_chat purge skipped for client {client_id}: {e}")
    try:
        # Tombstone: id/name/package/status/created_at stay for the admin list;
        # every contact/PII field goes. An emptied email also backstops the
        # login hard-lock - request-code starts from an email lookup.
        db.table("clients").update({
            "email": "", "phone": "", "address": "", "business_name": "",
            "business_tax_id": "", "profile_image": None, "owner_gender": None,
        }).eq("id", client_id).execute()
    except Exception as e:
        purge_errors.append(f"clients tombstone: {e}")
    client_auth.wipe_credentials(client_id)
    if purge_errors:
        alert("client_offboarding",
              [f"client {client_id}: archive OK (Drive file {uploaded['id']}) but purge "
               f"partially failed - clean up manually: {'; '.join(purge_errors)}"])

    return {"archived": True, "purged": not purge_errors, "drive_file_id": uploaded["id"]}

def _offboard_client(client_id: int, mode: str, reason: str = "") -> dict:
    """Shared closure/transfer flow. Order matters: billing stops FIRST (the
    whole point of both protocols is that a leaving client is never charged
    again), then platform access is revoked, then the record flips. Raises if
    the PayPal cancel fails - we must never report success while billing might
    continue. mode: 'closure' -> status 'closed', 'transfer' -> 'transferred'."""
    from core import google_data_purge
    client = get_client(client_id)
    if not client:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if client.get("status") in ("closed", "transferred"):
        return {"status": client["status"], "already_offboarded": True}
    run_started = google_data_purge.now()   # alerts from here on are this run's own record

    # 1 - stop billing
    sub = _client_subscription_info(client_id)
    subscription_cancelled = False
    if sub["subscription_id"]:
        cancel_reason = ("Client closed their account" if mode == "closure"
                         else "Client transferred to another agency")
        result = cancel_subscription(sub["subscription_id"], reason=cancel_reason)
        if result.get("cancelled"):
            subscription_cancelled = True
        else:
            # Cancel is only valid on a live subscription - if PayPal says it's
            # already cancelled/expired, billing is stopped and that's what counts
            try:
                live = get_subscription_status(sub["subscription_id"]).get("status")
            except Exception:
                live = "UNKNOWN"
            if live not in ("CANCELLED", "EXPIRED"):
                alert("client_offboarding", [
                    f"client {client_id} ({client.get('name')}): PayPal cancel FAILED for "
                    f"subscription {sub['subscription_id']} (live status: {live}) during {mode} - "
                    f"CANCEL IT MANUALLY NOW or the client keeps getting billed"
                ])
                raise HTTPException(status_code=502, detail=(
                    "ביטול המנוי ב-PayPal נכשל, ולכן לא השלמנו את הבקשה - "
                    "הצוות קיבל התראה ויטפל בביטול באופן ידני בהקדם. אפשר גם לפנות אלינו בצ'אט."))
        log_activity(client_id, "paypal_service", "subscription_cancelled",
                     {"mode": mode}, {"subscription_id": sub["subscription_id"]})

    # 2 - snapshot campaign performance BEFORE the disconnect kills our access;
    # it goes into the export/archive built at the end of this flow
    performance_snapshot = _collect_campaign_performance(client_id)

    # 3 - revoke our access everywhere (the client's accounts are untouched)
    disconnected = []
    for platform in _DISCONNECT_GROUPS:
        try:
            if _disconnect_platform(client_id, platform)["removed"]:
                disconnected.append(platform)
        except Exception as e:
            # Credentials that failed to delete must not block the offboarding -
            # but they are exactly what closure promises to remove, so alert
            alert("client_offboarding",
                  [f"client {client_id}: disconnect of {platform} failed during {mode}: {e}"])

    # 4 - flip the record; the hard lock in _require_session and the login
    # endpoints keys off this status
    new_status = "closed" if mode == "closure" else "transferred"
    update_client_status(client_id, new_status)
    log_activity(client_id, "client_agent",
                 "account_closed" if mode == "closure" else "account_transferred",
                 {"reason": reason, "subscription_cancelled": subscription_cancelled,
                  "disconnected": disconnected}, {})

    # 5 - build the final export NOW (it must capture the offboarding activity
    # rows just logged, and it must exist before the purge below deletes them).
    # Google-sourced data is left out of it (core/google_data_purge): it goes
    # to the long-term Drive archive and through our own mailbox, and the
    # client's Google data stays in their Google accounts anyway.
    export_json = ""
    try:
        export_json = json.dumps(
            google_data_purge.archive_safe_export(_build_client_export(client_id, performance_snapshot)),
            ensure_ascii=False, indent=2, default=str)
    except Exception as e:
        alert("client_offboarding",
              [f"client {client_id}: export build failed during {mode}: {e}"])

    # 6 - written confirmation to the client, with their data as an attachment
    # (the hard lock means this email is their only self-service copy)
    try:
        if client.get("email"):
            export_name = f"uallak-export-{client_id}.json" if export_json else ""
            # On departure nothing is deleted - the client gets his media (core/media_export): the folder stays
            from core import media_export
            media_link = media_export.folder_link(client_id)
            if mode == "closure":
                send_account_closed(client["email"], client.get("name", ""),
                                    export_name, export_json, client_id, media_link=media_link)
            else:
                send_account_transferred(client["email"], client.get("name", ""),
                                         export_name, export_json, client_id, media_link=media_link)
    except Exception as e:
        print(f"[offboarding] confirmation email failed for client {client_id} (non-fatal): {e}")

    # 6b - Google-sourced data goes NOW, whatever happens to the archive below:
    # Google-bearing live rows, the client's weekly-report entries and alerts,
    # each verified (privacy policy section 9)
    google = google_data_purge.end_of_client(client_id, run_started)
    if google["leftovers"] or google["unverified"] or google["error"]:
        alert("client_offboarding", [
            f"client {client_id}: Google data NOT fully removed during {mode} - "
            f"still present: {google['leftovers'] or '-'}, unverified: {google['unverified'] or '-'}, "
            f"error: {google['error'] or '-'}. Re-run with POST /api/admin/clients/{client_id}/archive."])

    # 7 - long-term archive to Drive, then purge the live rows (skipped, with
    # an alert, if the export could not be built or Drive isn't configured)
    if export_json:
        archive = _archive_and_purge_client(client_id, client, export_json)
    else:
        archive = {"archived": False, "purged": False, "reason": "export_build_failed"}

    alert("client_offboarding", [
        f"client {client_id} ({client.get('name')}) completed {mode}: "
        f"subscription {'cancelled' if subscription_cancelled else 'was not live'}, "
        f"disconnected: {', '.join(disconnected) or 'nothing was connected'}, "
        f"archive: {'Drive file ' + archive['drive_file_id'] if archive.get('archived') else 'FAILED - ' + str(archive.get('reason'))}, "
        f"google data: {'removed' if not (google['leftovers'] or google['unverified']) else 'LEFTOVERS - see alert'}, "
        f"reason: {reason or '-'}"
    ])

    return {"status": new_status, "subscription_cancelled": subscription_cancelled,
            "disconnected": disconnected, "archive": archive,
            "google_data": {"removed": google["removed"],
                            "complete": not (google["leftovers"] or google["unverified"])}}

class OffboardRequest(BaseModel):
    confirm_phrase: str
    reason: str = ""

# The exact phrases the client must type - checked server-side too, so a stray
# API call can never close an account by accident. One accepted phrase per UI
# language (the profile page shows the one matching the client's language).
CLOSE_CONFIRM_PHRASES = {"סגירת חשבון", "close account", "fermer le compte",
                          "إغلاق الحساب", "закрыть аккаунт"}
TRANSFER_CONFIRM_PHRASES = {"מעבר סוכנות", "transfer agency", "changer d'agence",
                             "نقل الوكالة", "смена агентства"}

@app.post("/api/client/close-account")
def client_close_account(req: OffboardRequest, request: Request, response: Response):
    # Plain `def`: PayPal cancel + provider revokes are blocking HTTP calls
    client_id = _require_session(request)
    if req.confirm_phrase.strip().lower() not in CLOSE_CONFIRM_PHRASES:
        raise HTTPException(status_code=400, detail={"code": "ERR_INVALID_CLOSE_PHRASE"})
    result = _offboard_client(client_id, "closure", req.reason.strip())
    response.delete_cookie("session", path="/")  # closure ends the session too
    return {"success": True, "data": result}

@app.post("/api/client/transfer-out")
def client_transfer_out(req: OffboardRequest, request: Request, response: Response):
    # Hard lock applies to transfers too - the client's copy of their data
    # rides the confirmation email as an attachment, not the dashboard
    client_id = _require_session(request)
    if req.confirm_phrase.strip().lower() not in TRANSFER_CONFIRM_PHRASES:
        raise HTTPException(status_code=400, detail={"code": "ERR_INVALID_TRANSFER_PHRASE"})
    result = _offboard_client(client_id, "transfer", req.reason.strip())
    response.delete_cookie("session", path="/")
    return {"success": True, "data": result}

@app.post("/api/admin/clients/{client_id}/archive")
def admin_archive_client(client_id: int, request: Request):
    """Manual retry for the Drive archive + purge, for offboardings that ran
    while Drive was unconfigured/unreachable (the alert names this endpoint).
    Plain `def`: Drive upload + PayPal/ad-platform reads are blocking."""
    _require_admin(request)
    client = get_client(client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    if client.get("status") not in OFFBOARDED_STATUSES:
        raise HTTPException(status_code=400, detail="Client is not offboarded - archive is for closed/transferred clients only")
    from core import google_data_purge
    # Also the retry for a closure whose Google step left something behind
    google = google_data_purge.end_of_client(client_id, google_data_purge.now())
    export_json = json.dumps(google_data_purge.archive_safe_export(_build_client_export(client_id)),
                             ensure_ascii=False, indent=2, default=str)
    return {"success": True, "data": {**_archive_and_purge_client(client_id, client, export_json),
                                      "google_data": google}}

# ─── Admin: delete a client completely (core/client_deletion.py) ─────────────
# Admin-session only, never mirrored on a client endpoint. Preview first (no
# changes), backup download, then the delete itself with the typed
# confirmation — every refusal is re-checked here, not only in the UI.

@app.get("/api/admin/clients/{client_id}/delete-preview")
def admin_delete_preview(client_id: int, request: Request):
    # Plain `def`: reads PayPal + the ad platforms for the warnings
    _require_admin(request)
    from core import client_deletion
    data = client_deletion.preview(client_id, _client_subscription_info)
    if not data.get("found"):
        raise HTTPException(status_code=404, detail={"code": "ERR_CLIENT_NOT_FOUND"})
    return {"success": True, "data": data}

@app.get("/api/admin/clients/{client_id}/delete-backup")
def admin_delete_backup(client_id: int, request: Request):
    # Everything about the client EXCEPT secrets (connections are platform +
    # account id + status only; every string is redacted). Downloading it is
    # what unlocks the delete without "delete without backup".
    # Google-sourced data is left out (core/google_data_purge): this file
    # outlives the client on the admin's machine, and the privacy policy
    # promises no Google data survives a deletion.
    _require_admin(request)
    from core import client_deletion, google_data_purge
    from core.redaction import redact_obj
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail={"code": "ERR_CLIENT_NOT_FOUND"})
    backup = {"backup_kind": "pre_deletion",
              **google_data_purge.archive_safe_export(_build_client_export(client_id)),
              **google_data_purge.backup_safe_extra(client_deletion.extra_backup(client_id))}
    client_deletion.mark_backup(client_id)
    return Response(
        content=json.dumps(redact_obj(backup), ensure_ascii=False, indent=2, default=str),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="uallak-client-{client_id}-backup.json"'})

class AdminDeleteClientRequest(BaseModel):
    confirm: str             # the client's exact name, or their id
    skip_backup: bool = False  # the explicit "delete without backup" tick

_DELETE_REFUSALS = {
    "not_found": (404, "ERR_CLIENT_NOT_FOUND"),
    "confirm_mismatch": (400, "ERR_CONFIRM_MISMATCH"),
    "backup_required": (400, "ERR_BACKUP_REQUIRED"),
    "in_progress": (409, "ERR_DELETE_IN_PROGRESS"),
}

@app.post("/api/admin/clients/{client_id}/delete")
def admin_delete_client(client_id: int, req: AdminDeleteClientRequest, request: Request):
    # Plain `def`: provider revokes + many deletes are blocking calls
    _require_admin(request)
    from core import client_deletion
    try:
        result = client_deletion.delete_client_full(
            client_id, req.confirm, req.skip_backup,
            revoke=_revoke_grant, revoke_groups=_DISCONNECT_GROUPS)
    except ValueError as e:
        reason = str(e)
        if reason.startswith("hard_stop:"):
            raise HTTPException(status_code=403, detail={"code": "ERR_PROTECTED_CLIENT",
                                                         "reasons": reason.split(":", 1)[1].split(",")})
        status, code = _DELETE_REFUSALS.get(reason, (400, "ERR_DELETE_REFUSED"))
        raise HTTPException(status_code=status, detail={"code": code})
    return {"success": True, "data": result}

# ─── Admin: bulk delete (core/bulk_delete.py) ────────────────────────────────
# One preview + one delete route per list kind (clients | leads |
# client_leads | alerts). Everything is re-validated here and in the module:
# the ids, the cap, protection and the typed "מחק N".

class BulkDeleteRequest(BaseModel):
    ids: list                    # preview: the selection; delete: THIS chunk
    confirm: str = ""
    skip_backup: bool = False    # clients only
    client_id: int = 0           # client_leads only: whose leads
    batch_id: str = ""           # delete: the batch this chunk belongs to
    batch_ids: list = []         # delete: the WHOLE batch, re-validated every chunk

_BULK_REFUSALS = {
    "unknown_kind": (404, "ERR_UNKNOWN_KIND"),
    "empty_selection": (400, "ERR_EMPTY_SELECTION"),
    "too_many": (400, "ERR_TOO_MANY"),
    "confirm_mismatch": (400, "ERR_CONFIRM_MISMATCH"),
    "client_required": (400, "ERR_CLIENT_REQUIRED"),
    "chunk_too_large": (400, "ERR_CHUNK_TOO_LARGE"),
    "not_in_batch": (400, "ERR_NOT_IN_BATCH"),
    "batch_mismatch": (409, "ERR_BATCH_MISMATCH"),
    "bad_batch_id": (400, "ERR_BAD_BATCH_ID"),
}

def _bulk_refusal(e: ValueError):
    from core.bulk_delete import BULK_DELETE_MAX
    status, code = _BULK_REFUSALS.get(str(e), (400, "ERR_BULK_REFUSED"))
    return HTTPException(status_code=status, detail={"code": code, "max": BULK_DELETE_MAX})

@app.post("/api/admin/bulk/{kind}/preview")
def admin_bulk_preview(kind: str, req: BulkDeleteRequest, request: Request):
    # Plain `def`: a client preview reads PayPal + the ad platforms
    _require_admin(request)
    from core import bulk_delete
    try:
        return {"success": True, "data": bulk_delete.preview(
            kind, req.ids, subscription_info=_client_subscription_info, client_id=req.client_id)}
    except ValueError as e:
        raise _bulk_refusal(e)

@app.post("/api/admin/bulk/{kind}/delete")
def admin_bulk_delete(kind: str, req: BulkDeleteRequest, request: Request):
    _require_admin(request)
    from core import bulk_delete
    # ONE chunk (at most bulk_delete.CHUNK_MAX[kind] items) per request, so no
    # request comes near the 300 s Cloud Run timeout
    try:
        return {"success": True, "data": bulk_delete.run(
            kind, req.ids, req.confirm, req.batch_id, req.batch_ids,
            skip_backup=req.skip_backup, client_id=req.client_id,
            revoke=_revoke_grant, revoke_groups=_DISCONNECT_GROUPS)}
    except ValueError as e:
        raise _bulk_refusal(e)

@app.get("/api/admin/bulk/batch/{batch_id}")
def admin_bulk_batch_status(batch_id: str, request: Request):
    # Resume after a closed window: which items of the batch are done
    _require_admin(request)
    from core import bulk_delete
    try:
        record = bulk_delete.batch_status(batch_id)
    except ValueError as e:
        raise _bulk_refusal(e)
    return {"success": True, "data": {"found": bool(record), "kind": record.get("kind"),
                                      "total": len(record.get("ids") or []),
                                      "results": record.get("results") or {},
                                      "audited": bool(record.get("audited")),
                                      # the chunk running right now: ids + current step
                                      "live": record.get("live")}}

@app.get("/api/admin/bulk/clients/backup")
def admin_bulk_clients_backup(request: Request, ids: str = ""):
    # ONE combined JSON for the selected clients, no secrets (same content as
    # the single pre-deletion backup). Marks each client's backup as taken.
    _require_admin(request)
    from core import bulk_delete, client_deletion
    from core.redaction import redact_obj
    try:
        clean = bulk_delete.validate("clients", ids.split(","))
    except ValueError as e:
        raise _bulk_refusal(e)
    combined = {"backup_kind": "pre_bulk_deletion", "exported_at": datetime.now(timezone.utc).isoformat(),
                "clients": []}
    for cid in clean:
        if not get_client(cid):
            continue
        combined["clients"].append({**_build_client_export(cid), **client_deletion.extra_backup(cid)})
        client_deletion.mark_backup(cid)
    return Response(
        content=json.dumps(redact_obj(combined), ensure_ascii=False, indent=2, default=str),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="uallak-clients-backup.json"'})

@app.get("/api/admin/clients/{client_id}/client-leads")
def admin_client_leads(client_id: int, request: Request):
    # The leads THIS client received (their customers) — read-only list for
    # the admin drawer, where bulk delete lives
    _require_admin(request)
    try:
        rows = client_leads_service.list_leads(client_id, limit=500)
    except Exception:
        rows = []   # table not migrated yet
    return {"success": True, "data": [
        {"id": r.get("id"), "name": r.get("name") or "", "phone": r.get("phone") or "",
         "email": r.get("email") or "", "status": r.get("status") or "", "source": r.get("source") or "",
         "created_at": r.get("created_at")} for r in rows]}

# ─── Google Ads OAuth (client connects their own ad account) ─────────────────

def _log_bad_oauth_state(provider: str, state: str, error: str = ""):
    # Every OAuth callback used to bounce a bad state back to the dashboard
    # without a log line, so an expired (>10 min) or tampered consent round
    # trip was indistinguishable from any other failure in Cloud Run logs.
    # Never logs the state value itself.
    reason = "missing" if not state else "invalid or expired (10-minute window)"
    print(f"[{provider} oauth] state check failed: {reason}"
          + (f" (provider error={error})" if error else ""))

# The dashboard's Google Ads card makes the client tick a staff-access consent
# (authorized uallak staff see the account + campaign performance and manage
# it) before connecting; the privacy policy's "who at uallak can see your
# data" section rests on it. Bump the version whenever that card text changes.
GOOGLE_ADS_STAFF_CONSENT = "staff_access_v1"

@app.get("/api/oauth/google-ads/start")
def google_ads_oauth_start(request: Request, consent: str = ""):
    # Plain `def`: the consent record is a blocking DB write
    client_id = _require_session(request)
    if consent != GOOGLE_ADS_STAFF_CONSENT:
        return RedirectResponse(url="/dashboard/?connect_error=google_ads_consent")
    log_activity(client_id, "client_agent", "google_ads_staff_access_consent",
                 {"version": GOOGLE_ADS_STAFF_CONSENT}, {})
    state = create_oauth_state_token(client_id)
    return RedirectResponse(url=google_ads_service.build_consent_url(state))

@app.get("/api/oauth/google-ads/callback")
def google_ads_oauth_callback(state: str = "", code: str = "", error: str = ""):
    # Identity comes from the signed state token, not the session cookie - the
    # browser arrives here from Google's domain and the state also blocks CSRF
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("google_ads", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=google_ads")
    if error or not code:
        print(f"[google_ads oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=google_ads")

    try:
        tokens = google_ads_service.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            print(f"[google_ads oauth] client {client_id}: token exchange returned no refresh_token")
            return RedirectResponse(url="/dashboard/?connect_error=google_ads")
        # Evidence for scope verification: must equal google_ads_service.ADS_SCOPES
        print(f"[google_ads oauth] client {client_id}: granted scopes {(tokens.get('scope') or '').split()}")

        # Which account: only an enabled, non-manager account is ever chosen
        # automatically, and only when it is the only one — otherwise the
        # client picks (google_ads_agent.connect_from_oauth). This used to take
        # listAccessibleCustomers()[0], which stored a wrong account for a
        # client whose login reaches six.
        from agents.google_ads_agent import connect_from_oauth, forget_grant
        outcome = connect_from_oauth(client_id, refresh_token)
        print(f"[google_ads oauth] client {client_id}: {outcome['outcome']}")
        if outcome["outcome"] != "no_accounts":
            # A NEW grant is stored: a dead record for the old one no longer
            # applies (core/google_ads_health) — clear it and the cached reads
            forget_grant(client_id)
        # Zero usable accounts is not an error the client caused: the
        # dashboard explains it plainly (create/finish an account, or talk to
        # us) instead of a "connection failed" notice
        if outcome["outcome"] in ("no_accounts", "no_enabled_account"):
            return RedirectResponse(url="/dashboard/?gads=none")
        if outcome["outcome"] == "choose":
            return RedirectResponse(url="/dashboard/?choose=google_ads")
        return RedirectResponse(url="/dashboard/?connected=google_ads")
    except google_ads_service.AdsApiVersionSunsetError as e:
        # OUR outage, not this client's. Distinct branch + admin alert because
        # the v21 sunset hid behind the generic redirect below for 13 days: the
        # client saw "try again", which is advice that could never work.
        from core.agent_base import agent_alert as _alert
        print(f"[google_ads oauth] client {client_id}: API VERSION SUNSET - {e}")
        _alert("google_ads_agent", [
            f"GOOGLE ADS API VERSION SUNSET - every Google Ads call is failing, "
            f"no client can connect (client {client_id} just hit it). {e}"])
        return RedirectResponse(url="/dashboard/?connect_error=google_ads_platform")
    except Exception as e:
        # Never swallow silently: a connect failure that only ever showed up as
        # a redirect param is a failure nobody finds out about.
        import traceback
        traceback.print_exc()
        from core.agent_base import agent_alert as _alert
        print(f"[google_ads oauth] client {client_id}: connect failed - {type(e).__name__}: {e}")
        _alert("google_ads_agent", [
            f"client {client_id}: Google Ads connect failed after consent - "
            f"{type(e).__name__}: {e}"])
        return RedirectResponse(url="/dashboard/?connect_error=google_ads")

def _round2_features(client_id: int) -> dict:
    """Which Google round-2 cards the dashboard may show. Both False while
    the flags are off — then nothing else is read."""
    from core.round2_flags import (analytics_enabled, drive_file_enabled, gmail_send_enabled,
                                   search_console_enabled)
    gmail = False
    if gmail_send_enabled():
        from core import gmail_agent_plan
        gmail = gmail_agent_plan.entitled(client_id)
    return {"gmail_send": gmail, "search_console": search_console_enabled(),
            "analytics": analytics_enabled(), "drive_file": drive_file_enabled()}

def _social_waiting(client_id: int) -> int:
    try:
        from core import social_queue
        return social_queue.waiting_count(client_id)
    except Exception:
        return 0

def _pose_frames() -> dict:
    """{"uri": bool} — admin setting uri_pose_frames_enabled (default ON). A
    failed read keeps the default (get_setting falls back), never an error."""
    try:
        return {"uri": admin_service.setting_on(admin_service.get_setting("uri_pose_frames_enabled", True))}
    except Exception:
        return {"uri": True}

def _google_ads_account_name(client_id: int, accounts: list) -> str:
    """The connected account's name for the Connections card ("" if unknown).
    Only looked up when an active Google Ads row exists; never raises."""
    if not any(a.get("platform") == "google_ads" and a.get("status") == "active" for a in accounts):
        return ""
    try:
        from agents.google_ads_agent import connection_info
        return connection_info(client_id).get("name", "")
    except Exception as e:
        print(f"[dashboard] google ads account name unavailable for client {client_id}: {e}")
        return ""

# ─── Google Ads: choosing WHICH customer account ──────────────────────────────
# After consent, a login that reaches more than one enabled account parks the
# connection as pending_selection and the dashboard asks the client to pick.
# Plain `def`: these call the Google Ads API.

class GoogleAdsAccountChoice(BaseModel):
    customer_id: str

@app.get("/api/google-ads/accounts")
def google_ads_accounts(request: Request, refresh: bool = False):
    # The picker: every account the client's OWN stored login can reach (the
    # same listing the admin's "החלף חשבון" uses). Also serves "change
    # account" later — no new consent while the token still has access.
    client_id = _require_session(request)
    from agents.google_ads_agent import client_account_options
    return {"success": True, "data": client_account_options(client_id, refresh=refresh)}

@app.post("/api/google-ads/select-account")
def google_ads_select_account(req: GoogleAdsAccountChoice, request: Request):
    client_id = _require_session(request)
    from agents.google_ads_agent import select_account
    result = select_account(client_id, req.customer_id, chosen_by="client")
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code", "ERR_SELECT_FAILED")})
    return {"success": True, "data": result}

# ─── Tag Manager: which container (the client sees and chooses) ──────────────
# core/gtm_connection. Plain `def`: Tag Manager API + homepage fetch.

@app.get("/api/gtm/connection")
def gtm_connection_status(request: Request, refresh: bool = False):
    # The GTM card's live state, loaded AFTER the dashboard: container name +
    # GTM-XXXX, does the site load it, does the stored grant still work
    client_id = _require_session(request)
    from core import gtm_connection
    return {"success": True, "data": gtm_connection.connection_view(client_id, refresh=refresh)}

@app.get("/api/gtm/containers")
def gtm_containers(request: Request):
    client_id = _require_session(request)
    from core import gtm_connection
    return {"success": True, "data": gtm_connection.container_options(client_id)}

class GtmContainerChoice(BaseModel):
    container_path: str

@app.post("/api/gtm/select-container")
def gtm_select_container(req: GtmContainerChoice, request: Request):
    client_id = _require_session(request)
    from core import gtm_connection
    result = gtm_connection.select_container(client_id, (req.container_path or "").strip())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code", "ERR_SELECT_FAILED"),
                                                     "state": result.get("state")})
    return {"success": True, "data": result["view"]}

@app.get("/api/admin/control-room/{client_id}/google-ads/accounts")
def admin_google_ads_accounts(client_id: int, request: Request, refresh: bool = False):
    # Every account the client's STORED login can reach, so the admin can
    # correct a wrong pick without the client re-running OAuth
    _require_admin(request)
    from agents.google_ads_agent import account_options
    return {"success": True, "data": account_options(client_id, refresh=refresh)}

@app.post("/api/admin/control-room/{client_id}/google-ads/account")
def admin_google_ads_select_account(client_id: int, req: GoogleAdsAccountChoice, request: Request):
    _require_admin(request)
    from agents.google_ads_agent import select_account
    result = select_account(client_id, req.customer_id, chosen_by="admin")
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code", "ERR_SELECT_FAILED")})
    return {"success": True, "data": result}

# ─── Google scopes: admin checklist + forced fresh consent (core/google_scopes) ─

@app.get("/api/admin/google/scopes")
def admin_google_scopes(request: Request, client_id: int = 27, live: bool = True):
    # READ-ONLY: the six scopes the code requests, and per stored Google
    # connection of this client the scopes its grant actually has (Google
    # tokeninfo). Never returns a token. Plain `def`: Google calls.
    _require_admin(request)
    from core import google_scopes
    return {"success": True, "data": google_scopes.diagnostic(client_id, live=live)}

@app.get("/api/admin/youtube/quota")
def admin_youtube_quota(request: Request):
    # READ-ONLY: today's YouTube uploads AND searches against the two project-wide daily
    # limits (our own tally on Google's Pacific day, core/youtube_quota) — what is left for ALL clients.
    _require_admin(request)
    from core import youtube_quota
    return {"success": True, "data": youtube_quota.status()}

@app.get("/api/admin/google-ads/quota")
def admin_google_ads_quota(request: Request):
    # READ-ONLY: today's Google Ads operations against the project-wide daily ceiling
    # (our own tally, core/google_ads_quota) — what is left for ALL clients. No Google call.
    _require_admin(request)
    from core import google_ads_quota
    # + HISTORY: the last recorded Keyword Planner answer with its own date and call facts. Never a live reading:
    # the page shows it below the live answer and labels it as history.
    from core import google_ads_service
    return {"success": True, "data": {**google_ads_quota.status(), "planner": google_ads_quota.planner_probe(),
                                      "planner_per_client_per_day": google_ads_quota.PLANNER_PER_CLIENT_PER_DAY,
                                      "now": google_ads_service.call_facts()}}

@app.get("/api/admin/dataforseo/report", dependencies=_admin_only)
def admin_dataforseo_report():
    # READ-ONLY, no vendor call: is the paid SEO-data connector on, today's measured spend against our own
    # (proposed) caps, the last balance read, every stored probe step with its date, and the audit estimate
    # built only from measured live costs (core/dataforseo_probe). Never returns the login.
    from core import dataforseo_probe
    return {"success": True, "data": dataforseo_probe.report()}


class DataforseoProbeRequest(BaseModel):
    mode: str                 # free | sandbox | live
    keyword: str = ""
    domain: str = ""
    url: str = ""
    confirm: str = ""         # live only: the typed word SPEND


class DataforseoSwitchRequest(BaseModel):
    on: bool

@app.get("/api/admin/dataforseo/switch", dependencies=_admin_only)
def admin_dataforseo_switch_status():
    # Is client work on the paid SEO-data connector switched on: the setting, the login, both. Never a secret.
    from core import dataforseo_connector
    return {"success": True, "data": dataforseo_connector.status()}

@app.post("/api/admin/dataforseo/switch", dependencies=_admin_only)
def admin_dataforseo_switch(req: DataforseoSwitchRequest):
    # The owner turns client work on the paid connector ON or OFF (the admin setting dataforseo_enabled) — the one
    # switch, by his own hand (scripts/dataforseo_switch.sh). It sends nothing and starts no audit. Other running
    # instances read the new value within a minute (admin_service.get_setting cache).
    from core import dataforseo_connector
    admin_service.update_settings({dataforseo_connector.SETTING: bool(req.on)})
    return {"success": True, "data": dataforseo_connector.status()}

@app.post("/api/admin/dataforseo/probe", dependencies=_admin_only)
def admin_dataforseo_probe(req: DataforseoProbeRequest):
    # The owner's own check, in his order (core/dataforseo_probe): `free` = the two unbilled reads (Israel/Hebrew
    # coverage, balance); `sandbox` = one call per endpoint on the vendor's free sandbox (dummy data); `live` = ONE
    # real call per endpoint, real money, behind the same ceiling as everything else and the typed word SPEND.
    # Made for no client; the client-work switch is not touched. Plain `def`: blocking vendor calls.
    from core import dataforseo_probe
    if req.mode == "free":
        return {"success": True, "data": dataforseo_probe.free()}
    # `queue` = ONE task on the vendor's queue (real money, the typed word SPEND); `collect` = one free look at it.
    if req.mode in ("queue", "collect"):
        if req.mode == "queue" and req.confirm != "SPEND":
            raise HTTPException(status_code=400, detail="a queued task spends real money: send confirm=SPEND")
        try:
            return {"success": True, "data": dataforseo_probe.queue_post(req.keyword) if req.mode == "queue"
                    else dataforseo_probe.queue_collect()}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    if req.mode not in ("sandbox", "live"):
        raise HTTPException(status_code=400, detail="mode must be free, sandbox, live, queue or collect")
    if req.mode == "live" and req.confirm != "SPEND":
        raise HTTPException(status_code=400, detail="a live run spends real money: send confirm=SPEND")
    try:
        return {"success": True, "data": dataforseo_probe.endpoints(req.mode, req.keyword, req.domain, req.url)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/admin/google-ads/connection")
def admin_google_ads_connection(request: Request, client_id: int = 27):
    # The REAL state of one client's Google Ads connection: never authorised / authorised and
    # readable / authorised but erroring (google_ads_agent.connection_probe). Costs ONE operation
    # when a consent and an account are stored. Never returns a token. Plain `def`: a Google call.
    _require_admin(request)
    from agents.google_ads_agent import connection_probe
    return {"success": True, "data": connection_probe(client_id)}

@app.get("/api/admin/google-ads/keyword-planner")
def admin_google_ads_keyword_planner(request: Request, client_id: int = 27, q: str = ""):
    # Does Google answer Keyword Planner NOW? ALWAYS a live call with this client's stored consent, never a stored
    # result: the ideas, or Google's refusal verbatim, with the call's time, developer-token header yes/no, the OAuth
    # project number and Google's words (google_ads_agent.keyword_planner_probe). Read-only. Never returns a token.
    _require_admin(request)
    from agents.google_ads_agent import keyword_planner_probe
    return {"success": True, "data": keyword_planner_probe(client_id, q)}

@app.get("/api/admin/google-ads/measurement")
def admin_google_ads_measurement(request: Request, client_id: int = 27):
    # Is anything being measured in this client's Google Ads account? Reads the account NOW (two
    # operations), compares with the site's published tags, stores and returns the state:
    # measuring / configured_silent / not_measured / unknown / not_connected (core/conversion_measurement).
    _require_admin(request)
    from core import conversion_measurement
    return {"success": True, "data": conversion_measurement.refresh(client_id)}

class IntakeResetRequest(BaseModel):
    confirm: str = ""
    include_lead: bool = False
    mode: str = "full"              # "characterization" = the deep characterization only
    include_goals: bool = False     # characterization mode: also the agreed goals
    cold_start: bool = False        # characterization mode: figures written in the brief are asked again

@app.get("/api/admin/intake-reset/{client_id}")
def admin_intake_reset_plan(client_id: int, request: Request):
    # READS ONLY: exactly what a characterisation reset would delete and what it keeps, whether the
    # interview can open afterwards, and the phrase to type (core/intake_reset).
    _require_admin(request)
    from core import intake_reset
    return {"success": True, "data": intake_reset.plan(client_id)}

@app.post("/api/admin/intake-reset/{client_id}")
def admin_intake_reset_run(client_id: int, req: IntakeResetRequest, request: Request):
    # The reset itself: typed phrase required, every removed row copied first, connections and the
    # brand brief verified unchanged afterwards. Never disconnects or re-authorises anything.
    _require_admin(request)
    from core import intake_reset
    try:
        return {"success": True, "data": intake_reset.run(client_id, req.confirm, include_lead=req.include_lead,
                                                          mode=req.mode, include_goals=req.include_goals,
                                                          cold_start=req.cold_start)}
    except intake_reset.ResetError as e:
        raise HTTPException(status_code=400, detail={"code": e.code, "message": e.detail})

@app.get("/api/admin/intake-times")
def admin_intake_times(request: Request, days: int = 90):
    # MEASURED intake times (READS ONLY): proposal builds, brief drafts, the wait for approval —
    # median / 90th percentile / slowest, with the number of samples each rests on (core/intake_sla)
    _require_admin(request)
    from core import intake_sla
    return {"success": True, "data": intake_sla.report(max(1, min(365, int(days))))}

# ── The domain layer (core/domain_file, docs/DOMAIN-LAYER.md): the trade-and-place key of a client and its shared file ──
class DomainKeyRequest(BaseModel):
    domain: str = ""
    label: str = ""
    country: str = "IL"
    city: str = ""
    city_label: str = ""
    by_name: str = ""
    research_again: bool = False

class DomainSettingsRequest(BaseModel):
    auto_approve_key: bool = False

@app.get("/api/admin/domain/{client_id}")
def admin_domain_view(client_id: int, request: Request):
    # READS ONLY: the client's key (proposed / approved), the shared file with each line's source and admitting rule
    _require_admin(request)
    from core import domain_key
    return {"success": True, "data": domain_key.admin_view(client_id)}

@app.post("/api/admin/domain/{client_id}/propose")
def admin_domain_propose(client_id: int, request: Request):
    # One small model call: which trade and place this business belongs to. Stored as proposed; used by nothing.
    _require_admin(request)
    from core import domain_key
    try:
        domain_key.propose(client_id)
    except Exception as e:
        raise HTTPException(status_code=400, detail={"code": type(e).__name__})
    return {"success": True, "data": domain_key.admin_view(client_id)}

@app.post("/api/admin/domain/{client_id}/approve")
def admin_domain_approve(client_id: int, req: DomainKeyRequest, request: Request):
    # The owner approves (or corrects) the key, then the day-one research runs INSIDE this request (one web-search
    # pass, about a minute; a fresh file for the same trade and place = no search at all).
    _require_admin(request)
    from core import domain_file, domain_key
    who = " ".join(str(req.by_name or "").split())[:30]
    try:
        domain_key.approve(client_id, req.dict(), by=f"owner:{who}" if who else "owner")
    except domain_file.PoolingRefused as e:
        raise HTTPException(status_code=400, detail={"code": e.code})
    ran = domain_key.research(client_id, force=req.research_again)
    return {"success": True, "data": {**domain_key.admin_view(client_id), "research": ran}}

@app.post("/api/admin/domain-settings")
def admin_domain_settings(req: DomainSettingsRequest, request: Request):
    # Who approves a new client's key: the owner (default) or the system. A setting, not a code change.
    _require_admin(request)
    from core import domain_key
    return {"success": True, "data": domain_key.set_auto_approve(req.auto_approve_key)}

@app.get("/api/admin/targets/audit")
def admin_targets_audit(request: Request):
    # Every client's agreed result target against what that client says a result is (READS ONLY)
    _require_admin(request)
    from core import intake_reset
    return {"success": True, "data": intake_reset.audit()}

@app.get("/api/admin/google-ads/search-reports")
def admin_google_ads_search_reports(request: Request, client_id: int = 27):
    # What people searched and the impression share SPLIT (lost to budget / lost to rank) for one
    # client, read NOW (two operations) and stored (core/search_reports). The decision groups are
    # empty, and say why, unless the account is measuring.
    _require_admin(request)
    from core import search_reports
    return {"success": True, "data": search_reports.refresh(client_id)}

@app.post("/api/admin/google-ads/goal")
def admin_google_ads_goal(request: Request, client_id: int = 27):
    # Runs google_ads_agent.set_performance_goal for one client (one model call) and returns the
    # goal or the named refusal: no budget / required inputs missing / account not measuring.
    _require_admin(request)
    from core.quarter_goals_actions import set_ads_goal
    return {"success": True, "data": set_ads_goal(client_id)}

@app.get("/api/admin/client-speech/net")
def admin_client_speech_net(request: Request, days: int = 30):
    # READ-ONLY: how often an agent's text failed the client-language check and the automatic
    # replacement (the last-resort net) went out, per agent (core/client_speech.net_report).
    _require_admin(request)
    from core import client_speech
    return {"success": True, "data": client_speech.net_report(max(1, min(int(days or 30), 90)))}

_RECONNECT_PRODUCTS = {"gtm": "core.gtm_service", "youtube": "core.youtube_service"}

@app.get("/api/admin/google/reconnect/{client_id}")
def admin_google_reconnect(client_id: int, request: Request, product: str = "gtm"):
    # Forces a FRESH consent (all six scopes, one screen) for an INTERNAL test
    # client — the Google demo video (client 27). The admin's browser goes to
    # Google; the grant lands on that client through the product's normal
    # callback. Never for a paying client: their grant is theirs to give.
    # Google Ads is not offered here: its consent needs the client's own
    # staff-access tick (GOOGLE_ADS_STAFF_CONSENT).
    _require_admin(request)
    client = get_client(client_id) or {}
    if not client:
        raise HTTPException(status_code=404, detail={"code": "ERR_NO_CLIENT"})
    if not client.get("billing_exempt"):
        raise HTTPException(status_code=403, detail={"code": "ERR_INTERNAL_CLIENTS_ONLY"})
    if product not in _RECONNECT_PRODUCTS:
        raise HTTPException(status_code=400, detail={"code": "ERR_PRODUCT", "allowed": list(_RECONNECT_PRODUCTS)})
    import importlib
    service = importlib.import_module(_RECONNECT_PRODUCTS[product])
    print(f"[google oauth] admin forced a fresh {product} consent for internal client {client_id}")
    return RedirectResponse(url=service.build_consent_url(create_oauth_state_token(client_id)))

# ─── Google Tag Manager OAuth (its own callback; the SAME six-scope consent) ─

@app.get("/api/oauth/gtm/start")
async def gtm_oauth_start(request: Request):
    client_id = _require_session(request)
    state = create_oauth_state_token(client_id)
    from core import gtm_service
    return RedirectResponse(url=gtm_service.build_consent_url(state))

@app.get("/api/oauth/gtm/callback")
def gtm_oauth_callback(state: str = "", code: str = "", error: str = ""):
    from core import gtm_service
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("gtm", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=gtm")
    if error or not code:
        print(f"[gtm oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=gtm")
    try:
        tokens = gtm_service.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            print(f"[gtm oauth] client {client_id}: token exchange returned no refresh_token")
            return RedirectResponse(url="/dashboard/?connect_error=gtm")

        # A DEFAULT only — the dashboard opens the container picker right after
        # this (?choose=gtm), showing it preselected (core/gtm_connection).
        # Prefer the container actually INSTALLED on the client's site (the
        # GTM-XXX id the tracking audit sees in the homepage HTML), else the
        # first container the grant can see.
        container = {}
        try:
            from agents.website_agent import get_tracking_status
            detected_id = ((get_tracking_status(client_id).get("detected") or {})
                           .get("gtm_container_id"))
            if detected_id:
                container = gtm_service.find_container_by_public_id(refresh_token, detected_id)
        except Exception as e:
            print(f"[gtm oauth] client {client_id}: site-container match failed ({e})")
        if not container:
            accounts = gtm_service.list_accounts(refresh_token)
            for account in accounts:
                containers = gtm_service.list_containers(refresh_token, account["path"])
                if containers:
                    container = containers[0]
                    break
        if not container:
            print(f"[gtm oauth] client {client_id}: authorized user has no GTM containers")
            return RedirectResponse(url="/dashboard/?connect_error=gtm_no_container")

        upsert_account(client_id, "google_tagmanager", container["path"], refresh_token, "active")
        # Record what Google actually GRANTED (granular consent lets a user
        # untick a scope): website_agent.gtm_missing_scopes reads this to ask
        # for a reconnect instead of failing at publish time
        granted = (tokens.get("scope") or "").split()
        log_activity(client_id, "website_agent", "gtm_api_connected",
                     {"container_path": container["path"],
                      "public_id": container.get("publicId", ""),
                      "container_name": container.get("name", ""),
                      "scopes": granted}, {})
        if gtm_service.missing_scopes(granted):
            print(f"[gtm oauth] client {client_id}: grant lacks {gtm_service.missing_scopes(granted)}")
        from core import gtm_connection
        gtm_connection.forget(client_id)
        return RedirectResponse(url="/dashboard/?connected=gtm&choose=gtm")
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=gtm")

# ─── YouTube OAuth (client connects their own channel — separate consent) ───

@app.get("/api/oauth/youtube/start")
async def youtube_oauth_start(request: Request):
    client_id = _require_session(request)
    state = create_oauth_state_token(client_id)
    from core import youtube_service
    return RedirectResponse(url=youtube_service.build_consent_url(state))

@app.get("/api/oauth/youtube/callback")
def youtube_oauth_callback(state: str = "", code: str = "", error: str = ""):
    from core import youtube_service
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("youtube", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=youtube")
    if error or not code:
        print(f"[youtube oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=youtube")
    try:
        tokens = youtube_service.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            print(f"[youtube oauth] client {client_id}: token exchange returned no refresh_token")
            return RedirectResponse(url="/dashboard/?connect_error=youtube")
        channel = youtube_service.get_own_channel(refresh_token)
        if not channel.get("channel_id"):
            # No channel yet - guided state, not an error (same pattern as
            # meta_content_agent's no-Page flow): park the token so the
            # detection scan can watch for the self-created channel, send
            # the guide, tell the dashboard what happens next.
            upsert_account(client_id, "youtube_pending", "pending_channel", refresh_token, "active")
            from agents.youtube_content_agent import send_channel_creation_guide
            send_channel_creation_guide(client_id)
            print(f"[youtube oauth] client {client_id}: no channel yet - guided + parked for detection")
            return RedirectResponse(url="/dashboard/?connected=youtube_no_channel")
        upsert_account(client_id, "youtube", channel["channel_id"], refresh_token, "active")
        # What Google actually GRANTED, as evidence for scope verification
        # (must equal youtube_service.YOUTUBE_SCOPES — never the full youtube scope)
        granted = (tokens.get("scope") or "").split()
        print(f"[youtube oauth] client {client_id}: granted scopes {granted}")
        log_activity(client_id, "youtube_content_agent", "account_connected",
                     {"channel_id": channel["channel_id"], "title": channel.get("title", ""),
                      "scopes": granted}, {})
        return RedirectResponse(url="/dashboard/?connected=youtube")
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=youtube")

# ─── Google verification ROUND 2 (docs/GOOGLE-ROUND2.md) ─────────────────────
# Both flows are OFF unless their flag is set (core/round2_flags). Off = every
# route below answers 404 and no consent URL is ever built, so round 1's scope
# submission is untouched.

def _round2_or_404(enabled: bool):
    if not enabled:
        raise HTTPException(status_code=404, detail="Not found")

@app.get("/api/oauth/gmail/start")
def gmail_oauth_start(request: Request):
    from core import gmail_agent_plan, gmail_service
    from core.round2_flags import gmail_send_enabled
    _round2_or_404(gmail_send_enabled())
    client_id = _require_session(request)
    if not gmail_agent_plan.entitled(client_id):
        return RedirectResponse(url="/dashboard/?connect_error=gmail_not_entitled")
    return RedirectResponse(url=gmail_service.build_consent_url(create_oauth_state_token(client_id)))

@app.get("/api/oauth/gmail/callback")
def gmail_oauth_callback(state: str = "", code: str = "", error: str = ""):
    from core import gmail_service
    from core.round2_flags import gmail_send_enabled
    _round2_or_404(gmail_send_enabled())
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("gmail", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=gmail")
    if error or not code:
        print(f"[gmail oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=gmail")
    try:
        tokens = gmail_service.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        granted = (tokens.get("scope") or "").split()
        if not refresh_token or gmail_service.SEND_SCOPE not in granted:
            print(f"[gmail oauth] client {client_id}: no refresh_token or gmail.send not granted ({granted})")
            if refresh_token:
                google_ads_service.revoke_token(refresh_token)
            return RedirectResponse(url="/dashboard/?connect_error=gmail")
        sender = gmail_service.sender_address(refresh_token)
        if not sender:
            google_ads_service.revoke_token(refresh_token)
            return RedirectResponse(url="/dashboard/?connect_error=gmail")
        upsert_account(client_id, "gmail_send", sender, refresh_token, "active")
        print(f"[gmail oauth] client {client_id}: granted scopes {granted}")
        log_activity(client_id, "gmail_outreach", "account_connected", {"scopes": granted}, {})
        return RedirectResponse(url="/dashboard/?connected=gmail")
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=gmail")

@app.get("/api/oauth/search-console/start")
def search_console_oauth_start(request: Request):
    from core import search_console_service
    from core.round2_flags import search_console_enabled
    _round2_or_404(search_console_enabled())
    client_id = _require_session(request)
    return RedirectResponse(url=search_console_service.build_consent_url(create_oauth_state_token(client_id)))

def _client_site_domain(client_id: int) -> str:
    from urllib.parse import urlparse
    site = next((a.get("account_id") for a in get_accounts(client_id)
                 if a.get("platform") == "wordpress" and a.get("status") == "active"), "") or ""
    return urlparse(site).netloc.lower() if site.startswith(("http://", "https://")) else ""

@app.get("/api/oauth/search-console/callback")
def search_console_oauth_callback(state: str = "", code: str = "", error: str = ""):
    from core import search_console_service as sc
    from core.round2_flags import search_console_enabled
    _round2_or_404(search_console_enabled())
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("search_console", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=search_console")
    if error or not code:
        print(f"[search_console oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=search_console")
    try:
        tokens = sc.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            return RedirectResponse(url="/dashboard/?connect_error=search_console")
        sites = sc.list_verified_sites(refresh_token)
        if not sites:
            # Nothing we could read — keep no grant we can't use
            google_ads_service.revoke_token(refresh_token)
            return RedirectResponse(url="/dashboard/?connect_error=search_console_no_sites")
        # The ONE property that is the client's site, or none: then the client picks it on the card
        # (search_console_service.pick_site: never the first of several)
        chosen = sc.pick_site(sites, _client_site_domain(client_id))
        upsert_account(client_id, "search_console", chosen, refresh_token, "active" if chosen else "pending")
        granted = (tokens.get("scope") or "").split()
        print(f"[search_console oauth] client {client_id}: granted scopes {granted}; {len(sites)} properties, "
              f"{'one picked' if chosen else 'the client chooses'}")
        log_activity(client_id, "rank_tracking", "account_connected",
                     {"scopes": granted, "sites": len(sites), "picked": bool(chosen)}, {})
        return RedirectResponse(url="/dashboard/?connected=" + ("search_console" if chosen else "search_console_pending"))
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=search_console")

def _newest_account(client_id: int, platform: str) -> dict:
    # THE row of a platform: the NEWEST (highest id) - the one upsert_account writes and get_client_secret reads.
    # get_accounts has no order: where an older duplicate row exists, "the first one" is a row no write ever
    # touches, and a saved choice would read back as never made.
    rows = [a for a in get_accounts(client_id) if a.get("platform") == platform]
    return max(rows, key=lambda a: int(a.get("id") or 0)) if rows else {}

def _search_console_row(client_id: int) -> dict:
    # Any status: 'pending' = consented, the property not chosen yet (the card lists them)
    return _newest_account(client_id, "search_console")

@app.get("/api/client/search-console/sites")
def client_search_console_sites(request: Request):
    # The client's verified Search Console properties, and which one we read
    from core import search_console_service as sc
    from core.round2_flags import search_console_enabled
    from core.secrets_vault import get_client_secret
    _round2_or_404(search_console_enabled())
    client_id = _require_session(request)
    row = _search_console_row(client_id)
    if not row:
        return {"success": True, "data": {"connected": False, "sites": [], "selected": ""}}
    try:
        sites = sc.list_verified_sites(get_client_secret(client_id, "search_console", any_status=True))
    except Exception as e:
        print(f"[search_console] client {client_id}: sites.list failed: {type(e).__name__}: {str(e)[:300]}")
        raise HTTPException(status_code=502, detail={"code": "ERR_SEARCH_CONSOLE"})
    return {"success": True, "data": {"connected": True,
                                      "selected": row.get("account_id", "") if row.get("status") == "active" else "",
                                      "sites": [s["site_url"] for s in sites]}}

class SearchConsoleSiteRequest(BaseModel):
    site_url: str

@app.post("/api/client/search-console/site")
def client_search_console_choose(req: SearchConsoleSiteRequest, request: Request):
    from core import rank_tracking
    from core import search_console_service as sc
    from core.round2_flags import search_console_enabled
    from core.secrets_vault import get_client_secret
    _round2_or_404(search_console_enabled())
    client_id = _require_session(request)
    if not _search_console_row(client_id):
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_CONNECTED"})
    refresh_token = get_client_secret(client_id, "search_console", any_status=True)
    # Only a property this grant really can read — never a typed-in URL
    if req.site_url not in [s["site_url"] for s in sc.list_verified_sites(refresh_token)]:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_SITE"})
    # One row per (client, platform): this replaces the property we read
    upsert_account(client_id, "search_console", req.site_url, refresh_token, "active")
    for provider in rank_tracking.PROVIDERS:
        if provider.id == "search_console":
            provider.forget(client_id)
    return {"success": True}

# ─── Google Analytics (round 2, ANALYTICS_ENABLED, off) ──────────────────────
# Read-only (analytics.readonly). One GA4 property per client, chosen from the
# properties THEIR login can read and stored in the row's account_id like the
# GTM container choice. Several properties → status 'pending' until chosen.

@app.get("/api/oauth/analytics/start")
def analytics_oauth_start(request: Request):
    from core import analytics_service
    from core.round2_flags import analytics_enabled
    _round2_or_404(analytics_enabled())
    client_id = _require_session(request)
    return RedirectResponse(url=analytics_service.build_consent_url(create_oauth_state_token(client_id)))

@app.get("/api/oauth/analytics/callback")
def analytics_oauth_callback(state: str = "", code: str = "", error: str = ""):
    from core import analytics_service as ga
    from core import site_traffic
    from core.round2_flags import analytics_enabled
    _round2_or_404(analytics_enabled())
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("analytics", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=analytics")
    if error or not code:
        print(f"[analytics oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=analytics")
    try:
        tokens = ga.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        granted = (tokens.get("scope") or "").split()
        if not refresh_token or ga.ANALYTICS_SCOPES[0] not in granted:
            print(f"[analytics oauth] client {client_id}: no refresh_token or scope not granted ({granted})")
            if refresh_token:
                google_ads_service.revoke_token(refresh_token)
            return RedirectResponse(url="/dashboard/?connect_error=analytics")
        properties = ga.list_properties(refresh_token)
        if not properties:
            # Nothing we could read — keep no grant we can't use
            google_ads_service.revoke_token(refresh_token)
            return RedirectResponse(url="/dashboard/?connect_error=analytics_no_properties")
        if len(properties) == 1:
            upsert_account(client_id, "google_analytics", properties[0]["property"], refresh_token, "active")
        else:
            # The client picks which one is their site (the dashboard card lists them)
            upsert_account(client_id, "google_analytics", "", refresh_token, "pending")
        site_traffic.forget(client_id)
        print(f"[analytics oauth] client {client_id}: granted scopes {granted}")
        log_activity(client_id, "site_traffic", "account_connected",
                     {"scopes": granted, "properties": len(properties)}, {})
        return RedirectResponse(url="/dashboard/?connected=analytics")
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=analytics")

def _analytics_row(client_id: int) -> dict:
    return _newest_account(client_id, "google_analytics")

@app.get("/api/client/analytics/properties")
def client_analytics_properties(request: Request):
    # The GA4 properties the client's own login can read, and which one we read
    from core import analytics_service as ga
    from core.round2_flags import analytics_enabled
    from core.secrets_vault import get_client_secret
    _round2_or_404(analytics_enabled())
    client_id = _require_session(request)
    row = _analytics_row(client_id)
    if not row:
        return {"success": True, "data": {"connected": False, "properties": [], "selected": ""}}
    try:
        properties = ga.list_properties(get_client_secret(client_id, "google_analytics", any_status=True))
    except Exception as e:
        print(f"[analytics] client {client_id}: accountSummaries failed: {type(e).__name__}")
        raise HTTPException(status_code=502, detail={"code": "ERR_ANALYTICS"})
    return {"success": True, "data": {"connected": True,
                                      "selected": row.get("account_id", "") if row.get("status") == "active" else "",
                                      "properties": properties}}

class AnalyticsPropertyRequest(BaseModel):
    property: str

@app.post("/api/client/analytics/property")
def client_analytics_choose(req: AnalyticsPropertyRequest, request: Request):
    from core import analytics_service as ga
    from core import site_traffic
    from core.round2_flags import analytics_enabled
    from core.secrets_vault import get_client_secret
    _round2_or_404(analytics_enabled())
    client_id = _require_session(request)
    # Every way this can fail is LOGGED with its reason and answered with its own code: a choice that does not
    # stick must never be silent (client 27, 2026-12-05: five properties listed, the row stayed pending).
    def refuse(status: int, code: str, why: str):
        print(f"[analytics choose] client {client_id}: NOT saved ({code}): {why}")
        raise HTTPException(status_code=status, detail={"code": code})
    if not _analytics_row(client_id):
        refuse(404, "ERR_NOT_CONNECTED", "no google_analytics row")
    refresh_token = get_client_secret(client_id, "google_analytics", any_status=True)
    if not refresh_token:
        refuse(409, "ERR_RECONNECT", "the stored grant could not be read")
    try:
        readable = [p["property"] for p in ga.list_properties(refresh_token)]
    except Exception as e:
        refuse(502, "ERR_ANALYTICS", f"accountSummaries failed: {type(e).__name__}: {str(e)[:300]}")
    # Only a property this grant really can read — never a typed-in id
    if req.property not in readable:
        refuse(400, "ERR_UNKNOWN_PROPERTY", f"not among the {len(readable)} properties this login reads")
    upsert_account(client_id, "google_analytics", req.property, refresh_token, "active")
    site_traffic.forget(client_id)
    # PROVEN, not assumed: the row every reader takes now says active with this property
    saved = _analytics_row(client_id)
    if saved.get("status") != "active" or saved.get("account_id") != req.property:
        refuse(500, "ERR_NOT_SAVED", f"after the write the row reads status={saved.get('status')} "
                                     f"chosen={'yes' if saved.get('account_id') else 'none'} (row {saved.get('id')})")
    print(f"[analytics choose] client {client_id}: saved, row {saved.get('id')} is active")
    return {"success": True, "data": {"selected": req.property}}

# ─── The client's OWN Google Drive (round 2, DRIVE_FILE_ENABLED, off) ────────
# drive.file only: the app manages the files it creates and nothing else in
# their Drive. Where files go is core/drive_storage.location — never decided
# here.

@app.get("/api/oauth/google-drive/start")
def google_drive_oauth_start(request: Request):
    from core import drive_file_service
    from core.round2_flags import drive_file_enabled
    _round2_or_404(drive_file_enabled())
    client_id = _require_session(request)
    return RedirectResponse(url=drive_file_service.build_consent_url(create_oauth_state_token(client_id)))

@app.get("/api/oauth/google-drive/callback")
def google_drive_oauth_callback(state: str = "", code: str = "", error: str = ""):
    from core import drive_file_service, drive_migration, drive_storage
    from core.round2_flags import drive_file_enabled
    _round2_or_404(drive_file_enabled())
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("google_drive", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=google_drive")
    if error or not code:
        print(f"[google_drive oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=google_drive")
    try:
        tokens = drive_file_service.exchange_code(code)
        refresh_token = tokens.get("refresh_token")
        granted = (tokens.get("scope") or "").split()
        if not refresh_token or drive_file_service.DRIVE_FILE_SCOPES[0] not in granted:
            print(f"[google_drive oauth] client {client_id}: no refresh_token or drive.file not granted ({granted})")
            if refresh_token:
                google_ads_service.revoke_token(refresh_token)
            return RedirectResponse(url="/dashboard/?connect_error=google_drive")
        client = get_client(client_id) or {}
        # Stored first (status active, account_id filled in below) so the
        # folder is created with THIS grant through drive_storage.as_client
        upsert_account(client_id, "google_drive_file", "pending_folder", refresh_token, "active")
        with drive_storage.as_client(client_id):
            folders = drive_file_service.create_folders(client.get("business_name") or client.get("name") or "")
        upsert_account(client_id, "google_drive_file", folders["root"], refresh_token, "active")
        # Nothing of theirs in our Shared Drive → their Drive is the home at
        # once. Otherwise files keep going to our Shared Drive until the team
        # has copied AND verified (core/drive_migration) and flips the pointer.
        try:
            needs_copy = drive_migration.has_files(client_id)
        except Exception as e:
            print(f"[google_drive oauth] client {client_id}: Shared Drive check failed: {type(e).__name__}")
            needs_copy = True    # unknown → never flip blind
        previous = drive_storage.record(client_id)
        drive_storage.save_record(client_id, {
            **previous, "root": folders["root"], "parent": folders["parent"], "link": folders["link"],
            "folders": folders["folders"], "connected_at": datetime.now(timezone.utc).isoformat(),
            "pointer": drive_storage.SHARED if needs_copy else drive_storage.CLIENT})
        log_activity(client_id, "drive_storage", "account_connected",
                     {"scopes": granted, "needs_migration": needs_copy}, {})
        if needs_copy:
            from core.chat_fallback import alert_once
            alert_once("drive_storage", client_id, "migration_needed",
                       f"client {client_id}: connected their own Google Drive — their existing files are "
                       f"still in our Shared Drive. Admin drawer → Drive migration: copy, verify, flip.", 7)
        return RedirectResponse(url="/dashboard/?connected=google_drive"
                                    + ("_pending" if needs_copy else ""))
    except Exception:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=google_drive")

@app.get("/api/client/google-drive/status")
def client_google_drive_status(request: Request):
    # Where the client's files live right now (the card's line)
    from core import drive_storage
    from core.round2_flags import drive_file_enabled
    _round2_or_404(drive_file_enabled())
    client_id = _require_session(request)
    where = drive_storage.location(client_id)
    rec = drive_storage.record(client_id)
    return {"success": True, "data": {"connected": bool(rec.get("root")), "where": where["kind"],
                                      "link": rec.get("link", "") if rec.get("root") else ""}}

class DriveMigrationRequest(BaseModel):
    step: str              # plan | copy | verify | flip | free
    confirm: str = ""

@app.post("/api/admin/clients/{client_id}/drive-migration")
def admin_drive_migration(client_id: int, req: DriveMigrationRequest, request: Request):
    # Plain `def`: Drive HTTP calls. One step per request, each re-checked here.
    from core import drive_migration
    from core.round2_flags import drive_file_enabled
    _round2_or_404(drive_file_enabled())
    _require_admin(request)
    steps = {"plan": lambda: drive_migration.plan(client_id),
             "copy": lambda: drive_migration.copy(client_id),
             "verify": lambda: drive_migration.verify(client_id),
             "flip": lambda: drive_migration.flip(client_id),
             "free": lambda: drive_migration.free_shared(client_id, req.confirm),
             "status": lambda: drive_migration.status(client_id)}
    if req.step not in steps:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_STEP"})
    try:
        result = steps[req.step]()
    except drive_migration.MigrationRefused as e:
        raise HTTPException(status_code=409, detail={"code": e.code, "detail": e.detail})
    if req.step in ("flip", "free"):
        log_activity(client_id, "drive_storage", f"drive_migration_{req.step}", {"by": "admin"}, result)
    return {"success": True, "data": result}

def _drive_usage_scan() -> dict:
    # Our Shared Drive storage per client, with an admin alert on each status
    # change across DRIVE_SHARED_ALERT_GB. Works whatever the round-2 flag
    # says: until drive.file is approved, OUR storage is what is being billed.
    from core import drive_storage
    ids = [c["id"] for c in list_clients() if c.get("id")]
    rows = drive_storage.shared_usage_scan(ids)
    return {"success": True, "data": {"threshold_bytes": drive_storage.shared_alert_bytes(), "clients": rows}}

@app.post("/api/admin/drive/usage-scan")
def admin_drive_usage_scan(request: Request):
    # The dashboard button (admin_session cookie)
    _require_admin(request)
    return _drive_usage_scan()

@app.get("/api/actions/reap", dependencies=_admin_only)
def actions_reap():
    # Cloud Scheduler job action-reaper (X-Admin-Key, every 5 minutes): ends
    # every approved action still `running` past its deadline — failed with a
    # reason, its alert closed, the client told in chat (agent_actions.reap_stuck).
    # Idempotent: a second run finds nothing new.
    from core import agent_actions
    try:
        return {"success": True, "data": agent_actions.reap_stuck(by="reaper")}
    except Exception as e:
        raise HTTPException(status_code=500, detail=type(e).__name__)

class ActionDriveRequest(BaseModel):
    actor: str = ""

@app.post("/api/actions/{proposal_id}/drive", dependencies=_admin_only)
def actions_drive(proposal_id: int, body: ActionDriveRequest = None):
    # The service calling itself (agent_actions.run_in_own_request, X-Admin-Key):
    # a post's production runs its WHOLE pass inside THIS request, so the CPU
    # is allocated for all of it (request-based CPU — no background work).
    # Claimed once; a second call answers already_driven.
    from core import agent_actions
    return {"success": True, "data": agent_actions.drive(proposal_id, "request", (body.actor if body else ""))}

@app.get("/api/drive/assets/scan", dependencies=_admin_only)
def drive_assets_scan():
    # Cloud Scheduler job drive-assets-scan (X-Admin-Key). Retention and the
    # stuck-working-copy cleanup run first, every time. Then the CHANGE CHECK
    # (core/drive_assets.daily_scan → check_changes): each connected folder's
    # Drive change token is asked what changed — nothing changed = no listing;
    # a folder is walked only when its token is missing/expired or a subfolder
    # appeared. Only new / changed files are described, inside the free cap.
    # What doesn't fit now continues on the every-minute tick.
    from core import drive_assets, media_inventory
    try:
        # the media library's retention rule (only clients whose manager switched it on)
        retention = media_inventory.run_retention()
        from core import asset_refs
        asset_refs.sweep_working_copies()        # a working copy whose operation never finished
    except Exception as e:
        print(f"[media_inventory] retention pass failed: {type(e).__name__}")
        retention = []
    try:
        return {"success": True, "data": {**drive_assets.daily_scan(200.0), "retention": retention}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=type(e).__name__)

class DriveAssetCreditsRequest(BaseModel):
    items: int = 0
    usd: float = None
    note: str = ""
    by_name: str = ""     # who loaded them (admin sessions carry no identity of their own)

@app.get("/api/admin/drive-assets/{client_id}")
def admin_drive_assets(client_id: int, request: Request):
    # The team's view of a client's index: meter (measured cost per item),
    # cap + quote, credits history
    _require_admin(request)
    from core import drive_assets, drive_folders
    state = drive_assets._load(client_id)
    return {"success": True, "data": {**drive_assets.view_state(client_id, state),
                                      "meter": state.get("meter") or {}, "credits": state.get("credits") or {},
                                      "cap_record": state.get("cap") or {}, "settings": drive_assets.settings(client_id),
                                      "folders": drive_folders.tree(client_id)}}

@app.post("/api/admin/drive-assets/{client_id}/credits")
def admin_drive_assets_credits(client_id: int, req: DriveAssetCreditsRequest, request: Request):
    # After the representative billed the client: load credits (items) —
    # indexing resumes exactly where it stopped
    _require_admin(request)
    from core import drive_assets
    name = re.sub(r"\s+", " ", str(req.by_name or "")).strip()[:30]
    try:
        view = drive_assets.load_credits(client_id, req.items, req.usd, by=f"admin:{name}" if name else "admin",
                                         note=req.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "data": {**view, "credits_view": drive_assets.credits_view(client_id)}}

# ─── Brand brief (core/brand_brief): review, edit, approve — staff only ─────

class BrandBriefEditRequest(BaseModel):
    text: str = None          # the whole brief (a section edit is sent as the recombined text)
    palette: dict = None      # {"variants": {label: {bg, fg, accent, muted}}, ...}
    by_name: str = ""

class BrandBriefApproveRequest(BaseModel):
    by_name: str = ""

def _brief_by(name: str) -> str:
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:30]
    return f"manager:{name}" if name else "manager"

@app.get("/api/admin/brand-brief/{client_id}")
def admin_brand_brief(client_id: int, request: Request):
    _require_admin(request)
    from core import brand_brief
    return {"success": True, "data": brand_brief.admin_view(client_id)}

@app.post("/api/admin/brand-brief/{client_id}/edit")
def admin_brand_brief_edit(client_id: int, req: BrandBriefEditRequest, request: Request):
    _require_admin(request)
    from core import brand_brief
    try:
        brand_brief.save_edit(client_id, req.text, req.palette, by=_brief_by(req.by_name))
    except brand_brief.BriefError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "data": brand_brief.admin_view(client_id)}

@app.post("/api/admin/brand-brief/{client_id}/approve")
def admin_brand_brief_approve(client_id: int, req: BrandBriefApproveRequest, request: Request):
    _require_admin(request)
    from core import brand_brief
    try:
        # The CLIENT approves the brief (governance §1). The owner may approve only on behalf of a client who
        # was asked and stayed silent 24 h; refused by name otherwise; recorded and shown as on-behalf.
        from core import brief_approval
        brief_approval.approve_on_behalf(client_id, req.by_name)
    except brand_brief.BriefError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "data": brand_brief.admin_view(client_id)}

@app.post("/api/admin/brand-brief/{client_id}/remigrate")
def admin_brand_brief_remigrate(client_id: int, req: BrandBriefApproveRequest, request: Request):
    # Re-run the migration from knowledge/brands/<id>.md (a new version; the file stays)
    _require_admin(request)
    from core import brand_brief
    try:
        brand_brief.remigrate(client_id, by=_brief_by(req.by_name))
    except brand_brief.BriefError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "data": brand_brief.admin_view(client_id)}

@app.post("/api/admin/brand-brief/{client_id}/draft")
def admin_brand_brief_draft(client_id: int, request: Request):
    # No brief yet: the intake agent drafts it now, inside this request
    _require_admin(request)
    from core import brand_brief
    out = brand_brief.draft_now(client_id)
    return {"success": bool(out.get("ok")), "data": {**brand_brief.admin_view(client_id), "result": out}}

@app.get("/api/admin/drive-assets/{client_id}/credits")
def admin_drive_assets_credits_view(client_id: int, request: Request):
    # The Control Room's credits section (staff only)
    _require_admin(request)
    from core import drive_assets
    return {"success": True, "data": drive_assets.credits_view(client_id)}

@app.post("/api/admin/drive-assets/{client_id}/redescribe")
def admin_drive_assets_redescribe(client_id: int, request: Request, limit: int = 200):
    # The description prompt improved (core/asset_describe.PROMPT_VERSION):
    # re-describe ONLY the assets an older version described (their group
    # copies follow). Each counts against the allowance like any description.
    _require_admin(request)
    from core import drive_assets
    return {"success": True, "data": drive_assets.queue_redescribe(client_id, limit)}

@app.get("/api/drive/usage-scan", dependencies=_admin_only)
def drive_usage_scan():
    # Daily Cloud Scheduler job (X-Admin-Key), same pattern as
    # /api/monitor/scan and /api/leads/volume-scan. Plain `def`: it walks
    # every client's folder in Drive.
    try:
        return _drive_usage_scan()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── Pull from Drive + the Drive diagnostic (admin only, core/drive_pull) ─────
# docs/DRIVE-PULL.md. The owner's OWN folder, shared with our service account,
# copied INSIDE Drive into a client's folder in our Shared Drive. No scope, no
# consent, no Picker. Every answer the page shows is a calm line.

class DrivePullBrowseRequest(BaseModel):
    ref: str = ""
    page_token: str = ""

class DrivePullStartRequest(BaseModel):
    client_id: int
    items: list = []
    target: str = "auto"

# ─── The agents as their own characters (core/agent_characters, /admin/characters/) ──

class CharacterReferenceRequest(BaseModel):
    agent: str
    url: str = ""
    media_id: str = ""


class CharacterUploadRequest(BaseModel):
    agent: str
    content_b64: str
    media_id: str = ""


class CharacterClearRequest(BaseModel):
    agent: str


class CharacterRefRemoveRequest(BaseModel):
    agent: str
    ref_id: str


class CharacterNotesRequest(BaseModel):
    agent: str
    notes: str = ""


class CharacterTestRequest(BaseModel):
    agent: str
    instruction: str = ""
    count: int = 3


class CharacterCandidateRequest(BaseModel):
    agent: str
    cand_id: str
    pose: str = ""
    outfit: str = ""
    framing: str = ""
    confirm: bool = False


class CharacterPoseRemoveRequest(BaseModel):
    pose_id: str


def _character_call(fn):
    from core import agent_characters
    try:
        return {"success": True, "data": fn()}
    except agent_characters.CharacterUnavailable as e:
        raise HTTPException(status_code=400, detail=e.message[:200])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)[:200])
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"{type(e).__name__}: {str(e)[:160]}")


@app.get("/api/admin/characters")
def admin_characters(request: Request):
    # The workspace, per agent: its reference SET, the test results waiting
    # for a decision, the running test, its pose library. No Higgsfield call.
    _require_admin(request)
    from core import agent_characters
    return {"success": True, "data": agent_characters.view()}


@app.post("/api/admin/characters/reference")
def admin_characters_reference(req: CharacterReferenceRequest, request: Request):
    # One more image into an agent's reference set, from a pasted https URL
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.add_reference(req.agent, url=req.url, media_id=req.media_id,
                                                                  by="admin"))


@app.post("/api/admin/characters/upload")
def admin_characters_upload(req: CharacterUploadRequest, request: Request):
    # One more image into the set from an uploaded file: sent through
    # Higgsfield's documented upload (POST /files/generate-upload-url)
    _require_admin(request)
    import base64 as _b64
    from core import agent_characters
    raw = req.content_b64.split(",", 1)[-1] if req.content_b64.startswith("data:") else req.content_b64
    try:
        content = _b64.b64decode(raw, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="the file could not be read")
    return _character_call(lambda: agent_characters.add_reference(req.agent, media_id=req.media_id,
                                                                  content=content, by="admin"))


@app.post("/api/admin/characters/reference/remove")
def admin_characters_reference_remove(req: CharacterRefRemoveRequest, request: Request):
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.remove_reference(req.agent, req.ref_id, by="admin"))


@app.post("/api/admin/characters/notes")
def admin_characters_notes(req: CharacterNotesRequest, request: Request):
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.set_notes(req.agent, req.notes, by="admin"))


@app.post("/api/admin/characters/clear")
def admin_characters_clear(req: CharacterClearRequest, request: Request):
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.clear_reference(req.agent, by="admin"))


@app.post("/api/admin/characters/generate")
def admin_characters_generate(req: CharacterTestRequest, request: Request, background_tasks: BackgroundTasks):
    # Test poses from the reference set, on the same path as a real post's
    # composite pose; runs in the background, the page polls. Credits on
    # uallak's key.
    _require_admin(request)
    from core import agent_characters
    out = _character_call(lambda: agent_characters.start_test(req.agent, req.instruction, req.count, by="admin"))
    background_tasks.add_task(agent_characters.run_test, req.agent.strip().lower(), out["data"]["poses"])
    return {"success": True, "data": agent_characters.view()}


@app.post("/api/admin/characters/candidate/save")
def admin_characters_candidate_save(req: CharacterCandidateRequest, request: Request):
    # "שמירה למאגר": background removed → the pose library, approved + tagged
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.save_candidate(req.agent, req.cand_id, req.pose, req.outfit,
                                                                   req.framing, by="admin"))


@app.post("/api/admin/characters/candidate/discard")
def admin_characters_candidate_discard(req: CharacterCandidateRequest, request: Request):
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.discard_candidate(req.agent, req.cand_id, by="admin"))


@app.post("/api/admin/characters/candidate/promote")
def admin_characters_candidate_promote(req: CharacterCandidateRequest, request: Request):
    # A generated result into the reference set — only with confirm: true
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.promote_candidate(req.agent, req.cand_id, confirm=req.confirm,
                                                                      by="admin"))


@app.post("/api/admin/characters/pose/remove")
def admin_characters_pose_remove(req: CharacterPoseRemoveRequest, request: Request):
    _require_admin(request)
    from core import agent_characters
    return _character_call(lambda: agent_characters.remove_pose(req.pose_id, by="admin"))


@app.get("/api/admin/characters/pose/{pose_id}")
def admin_characters_pose_image(pose_id: str, request: Request):
    # The pose's image for the workspace thumbnails (admin session only)
    _require_admin(request)
    from core import agent_characters
    if not agent_characters.POSE_ID_RE.match(pose_id or ""):
        raise HTTPException(status_code=400, detail="bad pose id")
    try:
        content = agent_characters.pose_bytes(pose_id)
    except Exception:
        raise HTTPException(status_code=404, detail="pose image not available")
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


def _serve_pose_image(src: dict):
    """A generated pose's image: our kept Drive copy (never expires), else a
    redirect to the provider's link (only when no copy was kept)."""
    from core import agent_characters
    if src.get("file_id"):
        try:
            content = agent_characters.kept_image(src["file_id"])
        except Exception:
            raise HTTPException(status_code=404, detail={"code": "not_found"})
        return Response(content=content, media_type=src.get("mime") or "image/png",
                        headers={"Cache-Control": "private, max-age=86400"})
    return RedirectResponse(url=src["url"], status_code=302)


@app.get("/api/admin/characters/candidate/{agent}/{cand_id}/image")
def admin_characters_candidate_image(agent: str, cand_id: str, request: Request):
    # A test candidate's image for the workspace: served from our copy
    _require_admin(request)
    from core import agent_characters
    try:
        src = agent_characters.candidate_image(agent, cand_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="candidate image not available")
    return _serve_pose_image(src)


@app.get("/api/admin/drive-pull/info")
def admin_drive_pull_info(request: Request):
    _require_admin(request)
    from core import drive_pull
    return {"success": True, "data": {"share_with": drive_pull.share_with(), "targets": list(drive_pull.TARGETS)}}

@app.post("/api/admin/drive-pull/browse")
def admin_drive_pull_browse(req: DrivePullBrowseRequest, request: Request):
    # READ-ONLY listing of the pasted folder, as the service account
    _require_admin(request)
    from core import drive_pull
    return {"success": True, "data": drive_pull.browse(req.ref, req.page_token)}

@app.post("/api/admin/drive-pull/start")
def admin_drive_pull_start(req: DrivePullStartRequest, request: Request):
    _require_admin(request)
    from core import drive_pull
    try:
        job = drive_pull.start(req.client_id, req.items, req.target, who="admin")
    except drive_pull.PullRefused as e:
        return {"success": False, "data": {"code": e.code, "text": e.text}}
    return {"success": True, "data": drive_pull.step(req.client_id) or job}

@app.post("/api/admin/drive-pull/{client_id}/step")
def admin_drive_pull_step(client_id: int, request: Request):
    # The page's poll: moves the job forward a little (≤ 25 s) and returns it
    _require_admin(request)
    from core import drive_pull
    return {"success": True, "data": drive_pull.step(client_id)}

@app.get("/api/admin/drive-pull/{client_id}")
def admin_drive_pull_latest(client_id: int, request: Request):
    _require_admin(request)
    from core import drive_pull
    return {"success": True, "data": drive_pull.latest(client_id)}

class DriveAddLinkRequest(BaseModel):
    client_id: int = 0
    link: str = ""

@app.post("/api/admin/drive-pull/add-link")
def admin_drive_pull_add_link(req: DriveAddLinkRequest, request: Request):
    # "Add by link": paste a file / folder link → copied inside Drive into the
    # client's videos/ images/ documents/ (core/drive_pull.add_by_link)
    _require_admin(request)
    from core import drive_pull
    try:
        out = drive_pull.add_by_link(req.client_id, req.link, who="admin")
    except drive_pull.PullRefused as e:
        return {"success": False, "data": {"code": e.code, "text": e.text,
                                           "share_with": getattr(e, "share_with", "")}}
    return {"success": True, "data": out}

class DriveFindAnywhereRequest(BaseModel):
    client_id: int = 0
    query: str = ""

@app.post("/api/admin/drive/find-anywhere")
def admin_drive_find_anywhere(req: DriveFindAnywhereRequest, request: Request):
    # READ-ONLY: a file by name / id anywhere the service account can see
    # (every client's folder) — admin only, never a client route
    _require_admin(request)
    from core import drive_pull, drive_service
    try:
        return {"success": True, "data": drive_pull.find_anywhere(req.query, req.client_id)}
    except Exception as e:
        return {"success": False, "data": {"code": drive_service.classify_error(e),
                                           "text": "Drive לא ענה לחיפוש כרגע. נסו שוב בעוד רגע."}}

class DriveAttachRequest(BaseModel):
    client_id: int
    file_id: str

@app.post("/api/admin/drive/attach")
def admin_drive_attach(req: DriveAttachRequest, request: Request):
    # Copy ONE file found anywhere into the client's connected folder. The
    # original is never moved or deleted.
    _require_admin(request)
    from core import drive_pull
    try:
        return {"success": True, "data": drive_pull.attach_existing(req.client_id, req.file_id, who="admin")}
    except drive_pull.PullRefused as e:
        return {"success": False, "data": {"code": e.code, "text": e.text,
                                           "share_with": getattr(e, "share_with", "")}}

@app.get("/api/admin/drive/merge/{client_id}")
def admin_drive_merge_plan(client_id: int, request: Request):
    # READ-ONLY: every folder named like the client, which one is connected,
    # file counts (core/drive_merge.plan)
    _require_admin(request)
    from core import drive_merge, drive_service
    try:
        return {"success": True, "data": drive_merge.plan(client_id)}
    except drive_merge.MergeRefused as e:
        return {"success": False, "data": {"code": e.code, "text": e.text}}
    except Exception as e:
        return {"success": False, "data": {"code": drive_service.classify_error(e),
                                           "text": "Drive לא ענה כרגע. נסו שוב בעוד רגע."}}

class DriveMergeRequest(BaseModel):
    source_folder_id: str

@app.post("/api/admin/drive/merge/{client_id}/start")
def admin_drive_merge_start(client_id: int, req: DriveMergeRequest, request: Request):
    # COPIES everything from the other folder into the connected one, same
    # sub-folders, skipping same name+size. Deletes nothing. Durable job —
    # progress through /api/admin/drive-pull/{client_id}/step.
    _require_admin(request)
    from core import drive_merge
    try:
        return {"success": True, "data": drive_merge.start(client_id, req.source_folder_id, who="admin")}
    except drive_merge.MergeRefused as e:
        return {"success": False, "data": {"code": e.code, "text": e.text}}

@app.get("/api/admin/drive/media-diagnose", dependencies=_admin_only)
def admin_drive_media_diagnose(client_id: int, find: str = ""):
    # READ-ONLY (X-Admin-Key): scripts/diagnose_media.py — the stored folder
    # id, the raw tree of every folder named like the client, the find tools'
    # answer for `find`. No token, no file body.
    from core import drive_merge
    try:
        return {"success": True, "data": drive_merge.media_diagnosis(client_id, find[:200])}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {str(e)[:300]}")

@app.get("/api/admin/drive/diagnose/{client_id}")
def admin_drive_diagnose(client_id: int, request: Request):
    # READ-ONLY: what Drive returns for the client's folder next to what the
    # Media tab and the agents show (core/drive_mirror.diagnose). Plain `def`.
    _require_admin(request)
    from core import drive_mirror
    try:
        return {"success": True, "data": drive_mirror.diagnose(client_id)}
    except Exception as e:
        from core import drive_service
        return {"success": True, "data": {"client_id": client_id, "findings": [
            f"Drive לא ענה לבדיקה ({drive_service.classify_error(e)}). נסו שוב בעוד רגע."]}}

# ─── Merchant Center: RETIRED 2026-10-21 ─────────────────────────────────────
# It never had a feature a client could see (no feed-status screen, the scan
# was never scheduled), so the `content` scope it requested could not pass
# Google's least-privilege review. The connect flow and the scope are gone.
# Grants made before that still sit in client_accounts: this one-time admin
# call revokes each at Google and deletes the rows (the same
# _disconnect_platform a client's own Disconnect uses). Safe to re-run.

@app.post("/api/admin/merchant-center/retire", dependencies=_admin_only)
def merchant_center_retire():
    # Plain `def`: one blocking revoke call per connected client
    rows = (db.table("client_accounts").select("client_id")
            .in_("platform", _DISCONNECT_GROUPS["merchant_center"]).execute().data or [])
    results = {}
    for client_id in sorted({r["client_id"] for r in rows if r.get("client_id")}):
        try:
            outcome = _disconnect_platform(client_id, "merchant_center")
            log_activity(client_id, "client_agent", "account_disconnected",
                         {"platform": "merchant_center", "revoked": outcome["revoked"],
                          "reason": "merchant_center_retired"}, {})
            results[client_id] = {"removed": outcome["removed"], "revoked": outcome["revoked"]}
        except Exception as e:
            results[client_id] = {"error": type(e).__name__}
    return {"success": True, "data": {"clients": results, "count": len(results)}}

# ─── Google Ads execution (admin/scheduler only) ─────────────────────────────

class CreateCampaignRequest(BaseModel):
    client_id: int
    name: str
    daily_budget_ils: float
    final_url: str
    keywords: list
    headlines: list
    descriptions: list
    locations: list = []
    languages: list = []

@app.post("/api/google-ads/create-campaign", dependencies=_admin_only)
def google_ads_create_campaign(req: CreateCampaignRequest):
    from agents.google_ads_agent import create_search_campaign
    spec = req.model_dump(exclude={"client_id"})
    result = create_search_campaign(req.client_id, spec)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class DraftCampaignRequest(BaseModel):
    # Shared by both ads agents' draft endpoints (Google below, Meta further
    # down) — the drafting inputs are identical; only the produced spec differs.
    client_id: int
    daily_budget_ils: float        # REQUIRED — never inferred from the proposal
    final_url: str = ""            # defaults to the client's connected site
    goal: str = ""                 # free text, e.g. "leads for weekday appointments"
    force_refresh_research: bool = False

@app.post("/api/google-ads/draft-campaign", dependencies=_admin_only)
def google_ads_draft_campaign(req: DraftCampaignRequest):
    # Researches the niche, then drafts a spec FROM that research. Creates
    # NOTHING — review the draft, then POST it to /create-campaign (which still
    # creates the campaign PAUSED). Plain `def`: web-search + LLM, both blocking.
    from agents.google_ads_agent import draft_campaign_spec
    result = draft_campaign_spec(req.client_id, req.daily_budget_ils, req.final_url,
                                 req.goal, req.force_refresh_research)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/google-ads/scan", dependencies=_admin_only)
def google_ads_scan():
    from agents.google_ads_agent import run_health_scan
    try:
        return {"success": True, "data": run_health_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/google-ads/weekly-report", dependencies=_admin_only)
def google_ads_weekly_report():
    from agents.google_ads_agent import run_weekly_report
    try:
        return {"success": True, "data": run_weekly_report()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── Meta OAuth (client connects their own ad account + Facebook Page) ───────

@app.get("/api/oauth/meta/start")
async def meta_oauth_start(request: Request):
    client_id = _require_session(request)
    state = create_oauth_state_token(client_id)
    return RedirectResponse(url=meta_service.build_consent_url(state))

@app.get("/api/oauth/meta/callback")
def meta_oauth_callback(state: str = "", code: str = "", error: str = ""):
    # Identity comes from the signed state token, not the session cookie - the
    # browser arrives here from Meta's domain and the state also blocks CSRF
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("meta", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=meta")
    if error or not code:
        print(f"[meta oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=meta")

    try:
        short_token = meta_service.exchange_code(code)["access_token"]
        # Never store the short-lived token - swap it for the ~60-day one now
        user_token = meta_service.exchange_long_lived(short_token)["access_token"]

        ad_accounts = meta_service.get_ad_accounts(user_token)
        pages = meta_service.get_pages(user_token)

        # One consent connects every asset the user has: ad account for the ads
        # agent, Page (+ linked Instagram) for the content agent. MVP: first of
        # each - multi-asset clients need a picker step (same known limitation
        # as Google Ads).
        connected = {}
        if ad_accounts:
            account = ad_accounts[0]
            if len(ad_accounts) > 1:
                print(f"[meta oauth] client {client_id}: {len(ad_accounts)} ad accounts, using {account['id']}")
            upsert_account(client_id, "meta_ads", account["id"], user_token, "active")
            connected["ad_account"] = account["id"]
        if pages:
            page = pages[0]
            if len(pages) > 1:
                print(f"[meta oauth] client {client_id}: {len(pages)} Pages, using {page['id']}")
            page_token = page.get("access_token") or user_token
            upsert_account(client_id, "meta_page", page["id"], page_token, "active")
            connected["page"] = page["id"]
            instagram_id = (page.get("instagram_business_account") or {}).get("id")
            if instagram_id:
                upsert_account(client_id, "meta_instagram", instagram_id, page_token, "active")
                connected["instagram"] = instagram_id
        else:
            # No Page (with or without an ad account) is a GUIDED state now,
            # not an error: park the user token so the detection scan can
            # watch me/accounts (no-assets case - the ads row already holds it
            # otherwise), send the create-your-Page guide, and tell the
            # dashboard to explain what happens next. The old
            # connect_error=no_meta_assets dead-end is gone on purpose.
            from agents.meta_content_agent import send_page_creation_guide
            if not ad_accounts:
                upsert_account(client_id, "meta_pending", "pending_page", user_token, "active")
                connected["pending_page_token"] = True
            send_page_creation_guide(client_id)
            log_activity(client_id, "meta_ads_agent", "account_connected", connected, {})
            return RedirectResponse(url="/dashboard/?connected=meta_no_page")

        log_activity(client_id, "meta_ads_agent", "account_connected", connected, {})
        return RedirectResponse(url="/dashboard/?connected=meta")
    except Exception as e:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=meta")

# ─── TikTok OAuth (client connects their own TikTok account) ────────────────

@app.get("/api/oauth/tiktok/start")
async def tiktok_oauth_start(request: Request):
    client_id = _require_session(request)
    state = create_oauth_state_token(client_id)
    return RedirectResponse(url=tiktok_service.build_consent_url(state))

@app.get("/api/oauth/tiktok/callback")
def tiktok_oauth_callback(state: str = "", code: str = "", error: str = ""):
    # Identity comes from the signed state token, not the session cookie - the
    # browser arrives here from TikTok's domain (same CSRF protection as Meta's)
    client_id = verify_oauth_state_token(state)
    if not client_id:
        _log_bad_oauth_state("tiktok", state, error)
        return RedirectResponse(url="/dashboard/?connect_error=tiktok")
    if error or not code:
        print(f"[tiktok oauth] client {client_id}: consent denied or no code (error={error})")
        return RedirectResponse(url="/dashboard/?connect_error=tiktok")

    try:
        tokens = tiktok_service.exchange_code(code)
        access_token, refresh_token = tokens["access_token"], tokens["refresh_token"]
        # user/info is DISPLAY data (name, avatar): a failure there must not
        # stop the connection — the account id comes from the token response
        user, info_log_id = {}, ""
        try:
            user, info_log_id = tiktok_service.get_user_info_with_log(access_token)
        except Exception as e:
            info_log_id = getattr(e, "log_id", "") or ""
            print(f"[tiktok oauth] client {client_id}: user/info failed (display data only): "
                  f"{type(e).__name__} log_id={info_log_id or '-'}")
        open_id, note = tiktok_service.account_open_id(tokens, user)
        if note:
            print(f"[tiktok oauth] client {client_id}: {note}")
        if not open_id:
            log_ids = f"token log_id={tokens.get('log_id') or '-'}, user/info log_id={info_log_id or '-'}"
            print(f"[tiktok oauth] client {client_id}: no open_id in the token response or user/info ({log_ids})")
            from core.chat_fallback import alert_once
            alert_once("tiktok_oauth", client_id, "tiktok_oauth:no_open_id",
                       f"client {client_id}: TikTok connect returned no open_id (account id) in the token "
                       f"response or user/info — nothing stored. {log_ids}. Give TikTok support the log_id.", 1)
            return RedirectResponse(url="/dashboard/?connect_error=tiktok_no_account")

        # The user can untick a scope on TikTok's consent screen. Stored
        # anyway (identity works); core/tiktok_grant records what THIS grant
        # covers, replacing any record of the previous grant, so a reconnect
        # clears "needs reconnect" at once. Scope names only, never a token.
        missing = tiktok_service.missing_scopes(tokens.get("scope", ""))
        if missing:
            print(f"[tiktok oauth] client {client_id}: consent did not grant {missing}")
        stored_token = tiktok_service.join_tokens(access_token, refresh_token)
        upsert_account(client_id, "tiktok", open_id, stored_token, "active")
        from core import performance, tiktok_grant
        tiktok_grant.clear(client_id)
        tiktok_grant.record_scopes(client_id, tokens.get("scope", ""))
        performance.forget_engagement(client_id, "tiktok")
        from core import client_state
        client_state.forget(client_id)
        from agents.tiktok_content_agent import forget_profile
        forget_profile(client_id)
        log_activity(client_id, "tiktok_content_agent", "account_connected",
                     {"open_id": open_id, "display_name": user.get("display_name", "")}, {})
        return RedirectResponse(url="/dashboard/?connected=tiktok")
    except Exception as e:
        import traceback
        traceback.print_exc()
        return RedirectResponse(url="/dashboard/?connect_error=tiktok")

@app.get("/api/client/tiktok/profile")
def client_tiktok_profile(request: Request):
    # The TikTok card's "connected as" (name + avatar): user.info.basic, read
    # live with the client's own grant, never stored (tiktok_content_agent).
    # Plain `def`: the TikTok call is blocking.
    client_id = _require_session(request)
    from agents import tiktok_content_agent
    try:
        profile = tiktok_content_agent.get_profile(client_id)
    except Exception as e:
        print(f"[tiktok profile] client {client_id}: {type(e).__name__}")
        profile = {"connected": True, "unavailable": True, "display_name": "", "avatar_url": ""}
    return {"success": True, "data": profile}

class TikTokSendRequest(BaseModel):
    drive_file_id: str

@app.post("/api/client/media/send-to-tiktok")
def client_media_send_to_tiktok(req: TikTokSendRequest, request: Request):
    # The video tile's "Send to TikTok" button. It does NOT send: it opens the
    # SAME send_tiktok_to_inbox approval card the media agent's chat offers
    # (core/agent_actions — validated there: the file must be a video in this
    # client's own media folder; no size cap; above the owner's threshold the
    # owner is asked instead and the client reads a calm line; no/old grant →
    # the connect_tiktok card instead). Only the client's Approve on that card
    # (or the owner's approval) uploads (Upload to Inbox, video.upload).
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    file_id = (req.drive_file_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", file_id):
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_REQUEST"})
    from core import agent_actions, client_state
    client = agent_actions._client(client_id)
    lang = agent_actions._lang(client_id)
    try:
        state = client_state.snapshot(client_id) or {}
    except Exception:
        state = {}
    media = state.get("media_folder") or {}
    # This one file, as the snapshot would list it; propose() re-proves it
    # (owner folder + video + size) before anything is stored
    here = {**state, "media_folder": {**media, "videos": [
        {"drive_file_id": file_id, "uploadable": True, "tiktok_uploadable": True}]}}
    result = agent_actions.propose(client_id, "client_chat", "media",
                                   {"name": "send_tiktok_to_inbox", "params": {"drive_file_id": file_id}},
                                   state=here, client=client,
                                   context={"language": lang, "message": "", "persona": "media"})
    data = {"persona": "media", "card": result.get("card"),
            "notice": result.get("notice") or result.get("clarify") or result.get("refuse") or "",
            "error": "" if result.get("card") else (result.get("error") or "not_offered")}
    if data["notice"]:
        from agents.client_agent import log_communication
        from agents.support_agent import persona_channel
        log_communication(client_id, "outbound", persona_channel("media"), data["notice"])
    return {"success": True, "data": data}

# ─── Meta execution (admin/scheduler only) ───────────────────────────────────

class MetaCreateCampaignRequest(BaseModel):
    client_id: int
    name: str
    daily_budget_ils: float
    final_url: str
    primary_text: str
    headline: str
    description: str = ""
    image_url: str = ""
    countries: list = []

@app.post("/api/meta-ads/create-campaign", dependencies=_admin_only)
def meta_ads_create_campaign(req: MetaCreateCampaignRequest):
    from agents.meta_ads_agent import create_link_campaign
    spec = req.model_dump(exclude={"client_id"})
    result = create_link_campaign(req.client_id, spec)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.post("/api/meta-ads/draft-campaign", dependencies=_admin_only)
def meta_ads_draft_campaign(req: DraftCampaignRequest):
    # Researches the niche, then drafts a spec FROM that research. Creates
    # NOTHING — the returned spec goes to /api/meta-ads/create-campaign after a
    # human reviews it, and that call still creates the campaign PAUSED.
    # Plain `def`: a web-search call plus an LLM call, both blocking.
    from agents.meta_ads_agent import draft_campaign_spec
    result = draft_campaign_spec(req.client_id, req.daily_budget_ils, req.final_url,
                                 req.goal, req.force_refresh_research)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/meta-ads/scan", dependencies=_admin_only)
def meta_ads_scan():
    from agents.meta_ads_agent import run_health_scan
    try:
        return {"success": True, "data": run_health_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/meta-ads/weekly-report", dependencies=_admin_only)
def meta_ads_weekly_report():
    from agents.meta_ads_agent import run_weekly_report
    try:
        return {"success": True, "data": run_weekly_report()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class MetaPublishRequest(BaseModel):
    client_id: int
    target: str            # facebook | instagram
    kind: str              # facebook: text|link|photo|video, instagram: photo|reel|story
    message: str = ""      # post text / caption
    media_url: str = ""    # PUBLIC http(s) URL - Meta fetches it server-side
    link: str = ""         # for facebook 'link' kind
    queue_item: str = ""   # the Social-tab item the owner APPROVED (core/social_queue) — required

@app.post("/api/meta-content/publish", dependencies=_admin_only)
def meta_content_publish(req: MetaPublishRequest):
    from agents.meta_content_agent import publish
    spec = req.model_dump(exclude={"client_id"})
    result = publish(req.client_id, spec)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class MetaReplyRequest(BaseModel):
    client_id: int
    comment_id: str
    message: str
    target: str = "facebook"

@app.post("/api/meta-content/reply", dependencies=_admin_only)
def meta_content_reply(req: MetaReplyRequest):
    from agents.meta_content_agent import reply_to_comment
    result = reply_to_comment(req.client_id, req.comment_id, req.message, req.target)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "unknown error"))
    return {"success": True, "data": result}

@app.get("/api/meta-content/inbox", dependencies=_admin_only)
def meta_content_inbox(client_id: int):
    from agents.meta_content_agent import get_inbox
    try:
        return {"success": True, "data": get_inbox(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/meta-content/scan", dependencies=_admin_only)
def meta_content_scan():
    # Two scans per scheduler hit: the comment/DM inbox sweep, plus detection
    # of self-created Pages for guided no-Page clients (see the meta skill's
    # No-Page flow) - piggybacked here so no extra Cloud Scheduler job exists
    from agents.meta_content_agent import run_inbox_scan, run_page_detection_scan
    try:
        return {"success": True, "data": {"inbox": run_inbox_scan(),
                                          "page_detection": run_page_detection_scan()}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/meta-content/engagement", dependencies=_admin_only)
def meta_content_engagement(client_id: int):
    from agents.meta_content_agent import get_engagement_summary
    try:
        return {"success": True, "data": get_engagement_summary(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── TikTok execution (admin/scheduler only) ─────────────────────────────────

class TikTokPublishRequest(BaseModel):
    client_id: int
    drive_file_id: str
    caption: str = ""

@app.post("/api/tiktok-content/publish", dependencies=_admin_only)
def tiktok_content_publish(req: TikTokPublishRequest):
    # Plain `def`: downloads from Drive + uploads to TikTok are blocking HTTP
    from agents.tiktok_content_agent import publish
    result = publish(req.client_id, {"drive_file_id": req.drive_file_id, "caption": req.caption})
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/tiktok-content/engagement", dependencies=_admin_only)
def tiktok_content_engagement(client_id: int):
    from agents.tiktok_content_agent import get_engagement_summary
    try:
        return {"success": True, "data": get_engagement_summary(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/admin/higgsfield/check", dependencies=_admin_only)
def higgsfield_check(client_id: int):
    # READ-ONLY (X-Admin-Key): is this client's stored Higgsfield key accepted?
    # Reads the SAME record media_agent reads (newest active client_accounts
    # row, platform higgsfield, via secrets_vault.use_vendor_key), reports its
    # SHAPE only (lengths, id:secret form — never any character of it) and one
    # free authenticated read (no credits). scripts/higgsfield_check.sh calls it.
    from core import media_gen_service as gen, vendor_tools
    from core.secrets_vault import use_vendor_key
    raw = use_vendor_key(client_id, "higgsfield", job="admin:higgsfield_check")
    if not raw:
        return {"success": True, "data": {"stored": False, "tile_status": vendor_tools.status(client_id, "higgsfield")}}
    # Since 2026-11-22 the card stores Key ID + Key Secret together ("id:secret").
    # An old single-part value is not sent at all: it can't authenticate
    probe = vendor_tools._check_higgsfield(raw) if gen.has_both_parts(raw) else "not_sent_single_part"
    return {"success": True, "data": {"stored": True, "shape": gen.key_shape(raw), "probe": probe,
                                      "both_parts": gen.has_both_parts(raw),
                                      "auth_scheme": "Key", "api_base": gen.API_BASE,
                                      "tile_status": vendor_tools.status(client_id, "higgsfield")}}

@app.get("/api/admin/tiktok/diagnose", dependencies=_admin_only)
def tiktok_diagnose(client_id: int, limit: int = 2, probe: bool = True):
    # READ-ONLY (X-Admin-Key): the last send_tiktok_to_inbox attempts — the
    # Drive file each card held, what that file is (container/codec/fps/size,
    # core/video_probe), its publish_id and TikTok's LIVE status/fail_reason.
    # No token or secret in the answer. scripts/tiktok_diagnose.sh calls it.
    from agents.tiktok_content_agent import diagnose
    try:
        return {"success": True, "data": diagnose(client_id, limit, probe_files=probe)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {str(e)[:300]}")

# ─── YouTube execution (admin/scheduler only) ────────────────────────────────

class YoutubePublishRequest(BaseModel):
    client_id: int
    drive_file_id: str
    title: str
    description: str = ""

@app.post("/api/youtube-content/publish", dependencies=_admin_only)
def youtube_content_publish(req: YoutubePublishRequest):
    # Plain `def`: downloads from Drive + uploads to YouTube are blocking HTTP
    from agents.youtube_content_agent import publish
    result = publish(req.client_id, {"drive_file_id": req.drive_file_id,
                                     "title": req.title, "description": req.description})
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/youtube-content/engagement", dependencies=_admin_only)
def youtube_content_engagement(client_id: int):
    from agents.youtube_content_agent import get_engagement_summary
    try:
        return {"success": True, "data": get_engagement_summary(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/youtube-content/scan", dependencies=_admin_only)
def youtube_content_scan():
    # Channel-creation detection for guided no-channel clients (see the
    # youtube skill's "No-channel flow") - no existing YouTube scan to
    # piggyback on, so this is its own scheduled job
    from agents.youtube_content_agent import run_channel_detection_scan
    try:
        return {"success": True, "data": run_channel_detection_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── Website (client connects their WordPress site — no OAuth, App Password) ─

class WebsiteConnectRequest(BaseModel):
    site_url: str
    username: str
    app_password: str

@app.post("/api/website/connect")
def website_connect(req: WebsiteConnectRequest, request: Request):
    # Session-gated like the OAuth starts; plain `def` — validation makes
    # blocking httpx calls to the client's site
    client_id = _require_session(request)
    from agents.website_agent import connect_site
    result = connect_site(client_id, req.site_url, req.username, req.app_password)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "connection failed"))
    return {"success": True, "data": result}

# One-click connect via WordPress core's "Authorize Application" screen - the
# DEFAULT path; /api/website/connect above stays as the manual fallback. See
# website_agent's "One-click connect" section (credential rotation) and
# wordpress_service.discover_authorization (when the screen can't work).
WP_CONNECT_NONCE_COOKIE = "wp_connect_nonce"
WP_CONNECT_COOKIE_PATH = "/api/website/authorize"

class WebsiteAuthorizeStartRequest(BaseModel):
    site_url: str

@app.post("/api/website/authorize/start")
def website_authorize_start(req: WebsiteAuthorizeStartRequest, request: Request):
    # JSON, not a redirect: the site must be probed first, and a failure needs
    # to come back as a localized code on the card, not a dead page. Plain
    # `def` - the probe is a blocking request to the client's site.
    client_id = _require_session(request)
    from urllib.parse import quote
    from agents.website_agent import start_authorize_connect
    from core.wordpress_service import normalize_site_url
    if not (req.site_url or "").strip():
        raise HTTPException(status_code=400, detail={"code": "ERR_SITE_URL_REQUIRED"})
    try:
        typed = normalize_site_url(req.site_url)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "ERR_SITE_URL_REQUIRED"})
    base = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")
    nonce = secrets.token_urlsafe(24)

    def return_urls(resolved_site: str):
        # Signed against the site as RESOLVED by the probe (www / https
        # redirects) - the exact URL the callback will store
        state = quote(create_wp_connect_state(client_id, resolved_site, nonce), safe="")
        return (f"{base}/api/website/authorize/callback?state={state}",
                f"{base}/api/website/authorize/rejected?state={state}")

    result = start_authorize_connect(client_id, typed, return_urls)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code", "ERR_WP_AUTHORIZE_FAILED")})
    response = JSONResponse({"success": True, "data": {
        "authorize_url": result["authorize_url"], "discovered": result["discovered"]}})
    # Lax: the callback is a top-level navigation back FROM the client's site
    response.set_cookie(WP_CONNECT_NONCE_COOKIE, nonce, max_age=30 * 60, httponly=True,
                        secure=True, samesite="lax", path=WP_CONNECT_COOKIE_PATH)
    return response

def _wp_connect_state(request: Request, state: str):
    # Session AND signed state AND nonce cookie must all agree - a link crafted
    # elsewhere (carrying someone else's site + password) fails here
    try:
        session_client = _require_session(request)
    except HTTPException:
        return None
    pinned = verify_wp_connect_state(state, request.cookies.get(WP_CONNECT_NONCE_COOKIE, ""))
    if not pinned or pinned[0] != session_client:
        return None
    return pinned

def _wp_connect_redirect(url: str):
    response = RedirectResponse(url=url, status_code=303)
    response.delete_cookie(WP_CONNECT_NONCE_COOKIE, path=WP_CONNECT_COOKIE_PATH)
    # The request that got us here carried the password in its URL - nothing
    # downstream gets it as a Referer
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.get("/api/website/authorize/callback")
def website_authorize_callback(request: Request, state: str = "", user_login: str = "",
                               password: str = "", success: str = ""):
    # WordPress appends site_url/user_login/password on approval. site_url is
    # deliberately IGNORED - the site comes from our signed state. Plain `def`:
    # rotation + validation are blocking calls to the client's site.
    pinned = _wp_connect_state(request, state)
    if not pinned:
        return _wp_connect_redirect("/dashboard/?connect_error=wordpress_expired")
    client_id, site_url = pinned
    from agents.website_agent import complete_authorize_connect, record_authorize_rejected
    if success == "false" or not password:
        # Older/odd WP builds can bounce a denial back to success_url
        record_authorize_rejected(client_id, site_url)
        return _wp_connect_redirect("/dashboard/?connect_error=wordpress_rejected")
    try:
        result = complete_authorize_connect(client_id, site_url, user_login, password)
    except Exception as e:
        print(f"[wordpress authorize] client {client_id}: {type(e).__name__}: {e}")
        alert("website_agent", [f"client {client_id}: WordPress one-click connect failed after "
                                f"approval - {type(e).__name__}: {e}"])
        return _wp_connect_redirect("/dashboard/?connect_error=wordpress_platform")
    if not result.get("success"):
        return _wp_connect_redirect("/dashboard/?connect_error=wordpress")
    return _wp_connect_redirect("/dashboard/?connected=wordpress")

@app.get("/api/website/authorize/rejected")
def website_authorize_rejected(request: Request, state: str = ""):
    pinned = _wp_connect_state(request, state)
    if pinned:
        from agents.website_agent import record_authorize_rejected
        record_authorize_rejected(pinned[0], pinned[1])
    return _wp_connect_redirect("/dashboard/?connect_error=wordpress_rejected")

# ─── Existing site: detect, then one of TWO paths ────────────────────────────
# Session-gated. Detection is anonymous (no credentials) so a client never has
# to know what their own site is built with — see website_agent's section note
# for why an uncertain result routes to a rebuild rather than a migration.

class ExistingSiteRequest(BaseModel):
    site_url: str

@app.post("/api/client/website/assess")
def client_website_assess(req: ExistingSiteRequest, request: Request):
    # Plain `def`: several blocking HTTP probes against the client's site.
    client_id = _require_session(request)
    from agents.website_agent import assess_existing_site
    if not (req.site_url or "").strip():
        raise HTTPException(status_code=400, detail={"code": "ERR_SITE_URL_REQUIRED"})
    return {"success": True, "data": assess_existing_site(client_id, req.site_url)}

@app.post("/api/client/website/migrate-request")
def client_website_migrate_request(request: Request):
    # Records the request and alerts the team with the runbook. Does NOT run a
    # migration — InstaWP's own flow needs an interactive human authorization
    # our backend cannot perform (see the website skill).
    client_id = _require_session(request)
    from agents.website_agent import request_migration
    result = request_migration(client_id)
    if not result.get("success"):
        code = result.get("code")
        raise HTTPException(status_code=400,
                            detail={"code": code} if code else result.get("errors", ["failed"]))
    return {"success": True, "data": result}

@app.post("/api/client/website/rebuild")
def client_website_rebuild(request: Request, background_tasks: BackgroundTasks):
    # Non-WordPress path. Captures the old site as REFERENCE, then goes through
    # the SAME request_self_provision gate as the "I have no site" button —
    # entitlement check, duplicate guard and billable-trigger audit included.
    client_id = _require_session(request)
    from agents.website_agent import start_rebuild_from_existing
    result = start_rebuild_from_existing(client_id, background_tasks)
    if not result.get("success"):
        code = result.get("code")
        detail = {"code": code} if code else result.get("errors", ["unknown error"])
        raise HTTPException(status_code=400, detail=detail)
    return {"success": True, "data": result}

@app.post("/api/website/self-provision")
def website_self_provision(request: Request, background_tasks: BackgroundTasks):
    # The client's "הקימו לי אתר" alternative to /connect when they have no
    # site at all. Deliberately no request body — see
    # website_agent.request_self_provision's docstring for why no params are
    # needed or wanted from the client here. Returns immediately; the actual
    # provisioning runs in background_tasks (real minutes) and reports back
    # via dashboard chat + website_provision_status in /api/dashboard.
    client_id = _require_session(request)
    from agents.website_agent import request_self_provision
    result = request_self_provision(client_id, background_tasks)
    if not result.get("success"):
        # {"code": "ERR_X"} pattern (see the i18n skill) whenever the agent
        # gave us one — e.g. ERR_WEBSITE_NOT_IN_PACKAGE, the real-money
        # entitlement gate — so the dashboard can localize it instead of
        # showing raw English straight through.
        code = result.get("code")
        detail = {"code": code} if code else result.get("errors", ["unknown error"])
        raise HTTPException(status_code=400, detail=detail)
    return {"success": True, "data": result}

# ─── Website execution (admin/scheduler only) ────────────────────────────────

class WebsitePublishRequest(BaseModel):
    client_id: int
    kind: str = "post"     # post | page
    title: str
    content: str           # HTML body - already generated, this is just the pipe
    excerpt: str = ""
    slug: str = ""
    status: str = "draft"  # draft by default - a human publishes (like PAUSED campaigns)

@app.post("/api/website/publish", dependencies=_admin_only)
def website_publish(req: WebsitePublishRequest):
    from agents.website_agent import publish_content
    result = publish_content(req.client_id, req.model_dump(exclude={"client_id"}))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class WebsiteUpdateRequest(BaseModel):
    client_id: int
    content_type: str = "post"  # post | page
    content_id: int
    fields: dict                # whitelisted in the agent (title/content/excerpt/slug/status/featured_media)

@app.post("/api/website/update", dependencies=_admin_only)
def website_update(req: WebsiteUpdateRequest):
    from agents.website_agent import update_content
    result = update_content(req.client_id, req.content_type, req.content_id, req.fields)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class WebsiteAltTextRequest(BaseModel):
    client_id: int
    media_id: int
    alt_text: str

@app.post("/api/website/alt-text", dependencies=_admin_only)
def website_alt_text(req: WebsiteAltTextRequest):
    from agents.website_agent import update_alt_text
    result = update_alt_text(req.client_id, req.media_id, req.alt_text)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class WebsiteSeoPluginRequest(BaseModel):
    client_id: int

@app.post("/api/website/install-seo-plugin", dependencies=_admin_only)
def website_install_seo_plugin(req: WebsiteSeoPluginRequest):
    from agents.website_agent import install_seo_plugin
    result = install_seo_plugin(req.client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class WebsiteProvisionRequest(BaseModel):
    client_id: int
    site_name: str = ""       # optional subdomain hint; InstaWP auto-names if empty
    logo_url: str = ""        # existing client logo (public URL) - drives brand palette
    industry_hint: str = ""   # NEUTRAL_PALETTES key fallback when no logo (e.g. "food", "b2b")

@app.post("/api/website/provision", dependencies=_admin_only)
def website_provision(req: WebsiteProvisionRequest):
    # Creates a BILLABLE hosted site (reserved InstaWP clone). This admin
    # endpoint is for manual overrides (custom site_name/logo/industry_hint);
    # the client's own self-service trigger is the narrower, parameter-free
    # POST /api/website/self-provision above. Plain `def`: provisioning polls
    # for minutes.
    from agents.website_agent import provision_site
    result = provision_site(req.client_id, req.site_name, req.logo_url, req.industry_hint)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/website/standards", dependencies=_admin_only)
def website_standards(client_id: int, auto_install_plugins: bool = True):
    from agents.website_agent import run_standards_check
    try:
        return {"success": True, "data": run_standards_check(client_id, auto_install_plugins)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/website/tracking", dependencies=_admin_only)
def website_tracking(client_id: int):
    # Tracking-tag audit (GA4/Pixel/GTM presence + expected-pixel discovery +
    # live conversion-event status when the GTM API consent exists) — the
    # data-quality gate for budget_agent's cross-platform comparison
    from agents.website_agent import get_tracking_status
    try:
        return {"success": True, "data": get_tracking_status(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/website/conversion-tracking", dependencies=_admin_only)
def website_conversion_tracking(client_id: int):
    from agents.website_agent import get_conversion_tracking_status
    try:
        return {"success": True, "data": get_conversion_tracking_status(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class ConfigureConversionRequest(BaseModel):
    client_id: int
    ga4_measurement_id: str = ""  # optional — falls back to the id detected on the site
    dry_run: bool = False         # True: the exact plan only, nothing written (docs/GTM-SAFETY.md)
    expected_plan_signature: str = ""   # optional: publish only if the plan still matches

@app.post("/api/website/configure-conversion", dependencies=_admin_only)
def website_configure_conversion(req: ConfigureConversionRequest):
    # Creates + PUBLISHES the client's conversion setup in their own GTM
    # container — or, with dry_run, returns the plan and writes nothing.
    # The client's own path is the approval card; this X-Admin-Key route
    # still works but every publish through it logs gtm_publish_without_card.
    # Plain `def`: multiple GTM API calls.
    from agents.website_agent import configure_lead_conversion, plan_lead_conversion
    if req.dry_run:
        result = plan_lead_conversion(req.client_id, req.ga4_measurement_id)
    else:
        result = configure_lead_conversion(
            req.client_id, req.ga4_measurement_id, via="admin_key",
            expected_plan={"signature": req.expected_plan_signature} if req.expected_plan_signature else None)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class WebsiteTrackingInstallRequest(BaseModel):
    client_id: int
    gtm_container_id: str = ""     # GTM-first: pass this ALONE when possible
    ga4_measurement_id: str = ""   # direct-install fallback (no GTM container)
    meta_pixel_id: str = ""        # direct-install fallback

@app.post("/api/website/install-tracking", dependencies=_admin_only)
def website_install_tracking(req: WebsiteTrackingInstallRequest):
    # Admin-triggered with explicit ids — never from a standing scan (a scan
    # can't know the client's container/property/pixel ids). Result includes
    # verified_on_homepage: False means the widget saved but the tag does NOT
    # render (unfiltered_html stripping / non-rendering sidebar) - manual look.
    from agents.website_agent import install_tracking_tags
    result = install_tracking_tags(req.client_id, req.gtm_container_id,
                                   req.ga4_measurement_id, req.meta_pixel_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class WebsiteLeadFormRequest(BaseModel):
    client_id: int
    page_id: int = 0   # optional override; 0 = find the contact page automatically

@app.post("/api/website/install-lead-form", dependencies=_admin_only)
def website_install_lead_form(req: WebsiteLeadFormRequest):
    # Manual/repair path only. Every site WE provision gets this automatically
    # at build time (provision_site → install_lead_capture_form), which is the
    # whole point — the client never touches an embed snippet. This endpoint is
    # for a site the client connected themselves, or a re-run after a fix.
    # Plain `def`: several blocking WP round trips.
    from agents.website_agent import install_lead_capture_form
    result = install_lead_capture_form(req.client_id, req.page_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/website/lead-capture-status", dependencies=_admin_only)
def website_lead_capture_status(client_id: int):
    # LIVE check — fetches the contact page anonymously and confirms it posts
    # to THIS client's capture URL. verified against the client's own token, so
    # a form left over from another client reports as a problem, not a success.
    from agents.website_agent import get_lead_capture_status
    try:
        return {"success": True, "data": get_lead_capture_status(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class WebsiteLandscapeRequest(BaseModel):
    client_id: int
    force_refresh: bool = False   # re-run the web search instead of using the 30-day cache

@app.post("/api/website/research-landscape", dependencies=_admin_only)
def website_research_landscape(req: WebsiteLandscapeRequest):
    # Competitor research (organic AND paid results) → a structured site build
    # brief. Runs automatically at the end of provision_site; this is the
    # re-run/repair path. Changes NOTHING on the site — v1 records the brief.
    # Plain `def`: web-search + LLM, both blocking.
    from agents.website_agent import research_site_landscape
    result = research_site_landscape(req.client_id, req.force_refresh)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/website/blueprint", dependencies=_admin_only)
def website_blueprint(client_id: int):
    # The most recent recorded build brief. Read-only and free — never triggers
    # new research (that is the POST above).
    from agents.website_agent import get_site_blueprint
    try:
        return {"success": True, "data": get_site_blueprint(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class WebsiteBrandRequest(BaseModel):
    client_id: int
    logo_url: str = ""
    industry_hint: str = ""

@app.post("/api/website/brand", dependencies=_admin_only)
def website_brand(req: WebsiteBrandRequest):
    # Re-runnable: when a client's logo arrives later (or a future
    # logo-generation agent produces one), call this to swap the neutral
    # palette for the real brand identity
    from agents.website_agent import apply_brand_identity
    return {"success": True,
            "data": apply_brand_identity(req.client_id, req.logo_url, req.industry_hint)}

class WebsitePopulateRequest(BaseModel):
    client_id: int
    items: list  # publish_content specs: [{kind,title,content,excerpt,slug,status}]

@app.post("/api/website/populate", dependencies=_admin_only)
def website_populate(req: WebsitePopulateRequest):
    from agents.website_agent import populate_site
    result = populate_site(req.client_id, req.items)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/website/overview", dependencies=_admin_only)
def website_overview(client_id: int):
    from agents.website_agent import get_site_overview
    try:
        return {"success": True, "data": get_site_overview(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/competitor-research", dependencies=_admin_only)
def competitor_research_inspect(client_id: int, lens: str, force_refresh: bool = False):
    # The raw research one lens produced, for inspecting/priming the cache
    # (media and ads agents consume this internally — this is how a human sees
    # what they were given). force_refresh=true spends a new web-search fee.
    from core import competitor_research
    try:
        return {"success": True, "data": competitor_research.research(
            client_id, lens, force_refresh=force_refresh)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/website/scan", dependencies=_admin_only)
def website_scan():
    from agents.website_agent import run_health_scan
    try:
        return {"success": True, "data": run_health_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── Organic SEO (admin/scheduler only — strategy routes to Johnny) ───────────

class SeoConnectToolRequest(BaseModel):
    client_id: int
    tool: str      # seoptimer | semrush | ahrefs (old per-client-key model; see seo_tools_service)
    api_key: str

@app.post("/api/seo/connect-tool", dependencies=_admin_only)
def seo_connect_tool(req: SeoConnectToolRequest):
    from agents.seo_agent import connect_tool
    result = connect_tool(req.client_id, req.tool, req.api_key)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/seo/audit", dependencies=_admin_only)
def seo_audit(client_id: int):
    # Free own-site audit (WP REST) — no tool units, no LLM
    from agents.seo_agent import audit_site
    try:
        return {"success": True, "data": audit_site(client_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/seo/research", dependencies=_admin_only)
def seo_research(client_id: int, force_refresh: bool = False):
    # Costs real money (client's tool units / web-search fee) — cached 7 days;
    # force_refresh burns a fresh run
    from agents.seo_agent import run_market_research
    result = run_market_research(client_id, force_refresh=force_refresh)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "research failed"))
    return {"success": True, "data": result}

class SeoStrategyRequest(BaseModel):
    client_id: int

@app.post("/api/seo/strategy", dependencies=_admin_only)
def seo_strategy(req: SeoStrategyRequest):
    from agents.seo_agent import build_strategy
    result = build_strategy(req.client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "strategy failed"))
    return {"success": True, "data": result}

class SeoWriteArticleRequest(BaseModel):
    client_id: int
    topic: str
    target_keyword: str = ""
    notes: str = ""

@app.post("/api/seo/write-article", dependencies=_admin_only)
def seo_write_article(req: SeoWriteArticleRequest):
    # Creates a WP DRAFT via website_agent — human publishes. Weekly cap +
    # quality gate enforced inside the agent (iron rules). Manual/ad-hoc use
    # only now — approved-strategy topics write themselves automatically
    # (see approve_strategy / run_seo_cycle).
    from agents.seo_agent import write_article
    result = write_article(req.client_id, req.topic, req.target_keyword, req.notes)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.post("/api/seo/approve-strategy", dependencies=_admin_only)
def seo_approve_strategy(req: SeoStrategyRequest):
    """Johnny's one remaining manual step for organic SEO — approving
    immediately writes as many queued articles as the weekly cap allows;
    run_seo_cycle advances the rest automatically each week from here."""
    from agents.seo_agent import approve_strategy
    result = approve_strategy(req.client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/seo/promotable", dependencies=_admin_only)
def seo_promotable(client_id: int, limit: int = 5):
    # Published articles ready for social cross-promotion (future media agent
    # calls agents/seo_agent.get_recent_articles_for_promotion directly)
    from agents.seo_agent import get_recent_articles_for_promotion
    return {"success": True, "data": get_recent_articles_for_promotion(client_id, limit)}

@app.get("/api/seo/cycle", dependencies=_admin_only)
def seo_cycle():
    from agents.seo_agent import run_seo_cycle
    try:
        return {"success": True, "data": run_seo_cycle()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ─── Media agent (generation + Drive org; admin/scheduler except folder link) ─

class MediaConnectAccountRequest(BaseModel):
    api_key: str  # the CLIENT'S Higgsfield Cloud API key (their plan, their card)

@app.post("/api/media/connect")
def media_connect_account(req: MediaConnectAccountRequest, request: Request):
    # Session-gated like /api/website/connect - the client pastes their OWN
    # Higgsfield API key (created at cloud.higgsfield.ai/api-keys on their own
    # paid plan), same self-service pattern as the WordPress Application
    # Password card. Plain `def`: no blocking calls here, but consistent with
    # the other connect endpoints.
    client_id = _require_session(request)
    from agents.media_agent import connect_generation_account
    result = connect_generation_account(client_id, req.api_key)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class MediaGenerateRequest(BaseModel):
    client_id: int
    brief: str
    platform: str = "instagram"

@app.post("/api/media/generate-image", dependencies=_admin_only)
def media_generate_image(req: MediaGenerateRequest):
    # Plain `def`: prompt-craft LLM + Imagen + Drive upload, all blocking
    from agents.media_agent import generate_image
    result = generate_image(req.client_id, req.brief, req.platform)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.post("/api/media/generate-video", dependencies=_admin_only)
def media_generate_video(req: MediaGenerateRequest):
    # Plain `def` and SLOW (Veo polls up to ~10 min) — the most expensive
    # call in the system; caps + cost tracking live in media_gen_service
    from agents.media_agent import generate_video
    result = generate_video(req.client_id, req.brief, req.platform)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class FilmingKitRequest(BaseModel):
    client_id: int
    topic: str

@app.post("/api/media/filming-kit", dependencies=_admin_only)
def media_filming_kit(req: FilmingKitRequest):
    from agents.media_agent import create_filming_kit
    result = create_filming_kit(req.client_id, req.topic)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class MediaTrendExamplesRequest(BaseModel):
    client_id: int

@app.post("/api/media/trend-examples", dependencies=_admin_only)
def media_trend_examples(req: MediaTrendExamplesRequest):
    # Sends the client real links to content working in their niche, into the
    # MEDIA specialist's chat thread. Plain `def` (web search + LLM, blocking).
    # `sent: False` is a normal success — it means research found no link it
    # could stand behind, or every link was already sent recently.
    from agents.media_agent import send_trend_examples
    result = send_trend_examples(req.client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class MediaPublishPrepRequest(BaseModel):
    client_id: int
    file_id: str

@app.post("/api/media/prepare-publish", dependencies=_admin_only)
def media_prepare_publish(req: MediaPublishPrepRequest):
    # Returns a public URL for a single Drive file — feed it to
    # /api/meta-content/publish as media_url
    from agents.media_agent import prepare_for_publishing
    return {"success": True, "data": prepare_for_publishing(req.client_id, req.file_id)}

@app.get("/api/media/weekly-checkin", dependencies=_admin_only)
def media_weekly_checkin():
    # THE sacred cadence: Cloud Scheduler, Saturdays 20:00 Asia/Jerusalem
    from agents.media_agent import run_weekly_media_checkin
    try:
        return {"success": True, "data": run_weekly_media_checkin()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/media/sync-site-folders", dependencies=_admin_only)
def media_sync_site_folders(client_id: int):
    from agents.media_agent import sync_website_media_folders
    return {"success": True, "data": {"pages": sync_website_media_folders(client_id)}}

# ─── Content docs (long-form scripts/homework as Google Docs) ────────────────

class ContentDocDeliverRequest(BaseModel):
    client_id: int
    title: str
    html_content: str
    doc_kind: str = "content"  # free-form: "script" | "homework" | "instructions" | ...
    body: str = ""             # optional override for the approval card's ask; Hebrew default otherwise

@app.post("/api/content-docs/deliver", dependencies=_admin_only)
def content_docs_deliver(req: ContentDocDeliverRequest):
    from agents.content_docs_agent import deliver_doc
    result = deliver_doc(req.client_id, req.title, req.html_content, req.doc_kind, req.body)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/admin/clients/{client_id}/content-docs")
def admin_content_docs(client_id: int, request: Request):
    """Admin dashboard drawer's visibility into delivered docs (session
    cookie, not X-Admin-Key — same browser-facing pattern as the SEO
    strategy/pending endpoints)."""
    _require_admin(request)
    from agents.content_docs_agent import list_delivered_docs
    return {"success": True, "data": list_delivered_docs(client_id)}

# ─── Avatar agent (distinct paid add-on — presenter characters + ElevenLabs voices) ──

class AvatarConnectRequest(BaseModel):
    # LEGACY (both keys in one form). Each key given is connected on its own
    # via core/vendor_tools; the dashboard uses /api/client/tools/{tool}/*
    heygen_key: str = ""
    elevenlabs_key: str = ""

@app.post("/api/avatar/connect")
def avatar_connect(req: AvatarConnectRequest, request: Request):
    # Session-gated self-service, same pattern as the Higgsfield card: the
    # client's OWN accounts, their payment methods, their keys
    client_id = _require_session(request)
    from agents.avatar_agent import connect_accounts
    result = connect_accounts(client_id, req.heygen_key, req.elevenlabs_key)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class AvatarConsentRequest(BaseModel):
    scope: str  # likeness | voice

@app.post("/api/avatar/consent")
def avatar_consent(req: AvatarConsentRequest, request: Request):
    # The MANDATORY recorded consent step - the client's own explicit
    # confirmation (checkbox in the dashboard card), logged with statement
    # version + timestamp. Every creation path re-checks it server-side.
    client_id = _require_session(request)
    from agents.avatar_agent import record_consent
    result = record_consent(client_id, req.scope)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class AvatarSourceRequest(BaseModel):
    client_id: int
    kind: str = "avatar"  # avatar | voice

@app.post("/api/avatar/request-source", dependencies=_admin_only)
def avatar_request_source(req: AvatarSourceRequest):
    from agents.avatar_agent import request_source_kit
    result = request_source_kit(req.client_id, req.kind)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class AvatarCreateRequest(BaseModel):
    client_id: int
    avatar_name: str = ""

@app.post("/api/avatar/create", dependencies=_admin_only)
def avatar_create(req: AvatarCreateRequest):
    # Consent-gated in the agent; plain `def` - the Drive copy blocks
    from agents.avatar_agent import create_avatar
    result = create_avatar(req.client_id, req.avatar_name)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class AvatarVoiceRequest(BaseModel):
    client_id: int
    file_ids: list[str] = []   # which recordings to clone from (default: the newest five)

@app.post("/api/avatar/create-voice", dependencies=_admin_only)
def avatar_create_voice(req: AvatarVoiceRequest):
    # Voice-cloning consent is re-checked inside; without it nothing is cloned
    from agents.avatar_agent import create_voice_clone
    result = create_voice_clone(req.client_id, req.file_ids or None)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=_creative_refusal(result))
    return {"success": True, "data": result}

class AvatarTierRequest(BaseModel):
    client_id: int
    tier_id: str  # basic | advanced | enhanced | custom (PRICING["avatar"])

@app.post("/api/avatar/set-tier", dependencies=_admin_only)
def avatar_set_tier(req: AvatarTierRequest):
    from agents.avatar_agent import set_tier
    result = set_tier(req.client_id, req.tier_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

class AvatarVideoRequest(BaseModel):
    client_id: int
    script_text: str = ""
    avatar_id: str = ""         # the character (GET /api/avatar/list); auto-picked when exactly one
    provider: str = ""          # higgsfield (the one presenter provider; HeyGen retired)
    voice_kind: str = ""        # recording | clone
    voice_file_id: str = ""     # the recording, when voice_kind = recording

@app.post("/api/avatar/generate-video", dependencies=_admin_only)
def avatar_generate_video(req: AvatarVideoRequest):
    # SLOW (a render polls up to ~10 min). Tier + minutes gates in the agent;
    # core/avatar_video checks gate, length, character, consent, missing tool
    from agents.avatar_agent import generate_avatar_video
    voice = ({"kind": req.voice_kind, "file_id": req.voice_file_id} if req.voice_kind else None)
    result = generate_avatar_video(req.client_id, req.script_text, req.avatar_id, req.provider, voice)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=_creative_refusal(result))
    return {"success": True, "data": result}

def _creative_refusal(result: dict) -> dict:
    # The plain Hebrew sentence (e.g. an ElevenLabs error) and which tool is
    # missing travel with the codes — never a key or a vendor response body
    return {"errors": result.get("errors", ["unknown error"]), "code": result.get("code", ""),
            "message_he": result.get("message_he", ""), "missing": result.get("missing", [])}

@app.get("/api/avatar/usage", dependencies=_admin_only)
def avatar_usage(client_id: int):
    from agents.avatar_agent import get_monthly_usage
    return {"success": True, "data": get_monthly_usage(client_id)}

@app.get("/api/avatar/list", dependencies=_admin_only)
def avatar_list(client_id: int):
    # The multi-avatar picker's data source - pass a chosen avatar_id to
    # /api/avatar/generate-video (default only auto-picks when exactly one)
    from agents.avatar_agent import list_ready_avatars
    return {"success": True, "data": {"avatars": list_ready_avatars(client_id)}}

# ─── Creative tools, one card per tool (core/vendor_tools) ──────────────────

_TOOL_ERRORS_HE = {
    "unknown_tool": "הכלי הזה לא מוכר.",
    "empty_key": "צריך להדביק את המפתח לפני החיבור.",
    "consent_required": "כדי להמשיך צריך לסמן את האישור לשימוש בדמות שלך.",
    "key_rejected": "הכלי דחה את המפתח. כדאי להעתיק אותו שוב מהחשבון שלך ולנסות שוב.",
    "missing_key_id": "חסר מזהה המפתח (Key ID). מדביקים אותו בתיבה הראשונה — שום דבר לא נשמר.",
    "missing_key_secret": "חסר סוד המפתח (Key Secret). מדביקים אותו בתיבה השנייה — שום דבר לא נשמר.",
    "check_unreachable": "לא הצלחנו לבדוק את המפתח כרגע, ולכן שום דבר לא נשמר. נסו שוב בעוד רגע.",
    "not_connected": "הכלי הזה עוד לא מחובר.",
    "unknown_provider": "ספק הווידאו הזה לא מוכר.",
}

def _tool_error(e) -> HTTPException:
    code = getattr(e, "code", "") or "unknown"
    return HTTPException(status_code=400, detail={"code": code,
                         "message_he": _TOOL_ERRORS_HE.get(code, "משהו לא הצליח. ננסה שוב בעוד רגע.")})

def _creative_state_changed(client_id: int):
    # The agents' snapshot (client_state.creative_tools / .voice) must not
    # say "not connected" for two minutes after the client just connected
    from core import client_state
    client_state.forget(client_id)

class ToolConnectRequest(BaseModel):
    api_key: str = ""
    consent: bool = False
    # Two-part credentials (Higgsfield): the card's two boxes
    key_id: str = None
    key_secret: str = None

class ToolProviderRequest(BaseModel):
    provider: str

@app.get("/api/client/tools")
def client_tools(request: Request):
    client_id = _require_session(request)
    from core import avatar_video, vendor_tools
    return {"success": True, "data": {"tools": vendor_tools.statuses(client_id),
                                      "providers": avatar_video.providers_view(client_id)}}

@app.post("/api/client/tools/provider")
def client_tools_provider(req: ToolProviderRequest, request: Request):
    client_id = _require_session(request)
    from core import vendor_tools
    try:
        vendor_tools.set_default_provider(client_id, req.provider)
    except vendor_tools.ToolError as e:
        raise _tool_error(e)
    _creative_state_changed(client_id)
    return {"success": True, "data": {"provider": req.provider}}

@app.post("/api/client/tools/{tool}/connect")
def client_tool_connect(tool: str, req: ToolConnectRequest, request: Request):
    # The key is never echoed back or logged; a rejected key is not stored
    client_id = _require_session(request)
    from core import vendor_tools
    try:
        result = vendor_tools.connect(client_id, tool, req.api_key, req.consent,
                                      key_id=req.key_id, key_secret=req.key_secret)
    except vendor_tools.ToolError as e:
        raise _tool_error(e)
    _creative_state_changed(client_id)
    return {"success": True, "data": result}

@app.post("/api/client/tools/{tool}/test")
def client_tool_test(tool: str, request: Request):
    client_id = _require_session(request)
    from core import vendor_tools
    try:
        result = vendor_tools.test(client_id, tool)
    except vendor_tools.ToolError as e:
        raise _tool_error(e)
    _creative_state_changed(client_id)
    return {"success": True, "data": result}

@app.post("/api/client/tools/{tool}/disconnect")
def client_tool_disconnect(tool: str, request: Request):
    # Deletes ONLY this tool's key - every other tool stays connected
    client_id = _require_session(request)
    from core import vendor_tools
    try:
        result = vendor_tools.disconnect(client_id, tool)
    except vendor_tools.ToolError as e:
        raise _tool_error(e)
    _creative_state_changed(client_id)
    return {"success": True, "data": result}

# ─── Online store, READ-ONLY (agents/store_agent, docs/STORE.md) ────────────

@app.get("/api/client/store")
def client_store_status(request: Request):
    # Connected or not + method; never a key
    client_id = _require_session(request)
    from agents import store_agent
    return {"success": True, "data": store_agent.status(client_id)}

# One-click store connection: WooCommerce's OWN authorization screen
# (/wc-auth/v1/authorize, scope=read — docs/STORE.md). The client logs in to
# their store and presses Approve; the store POSTs a read-only key to our
# callback. No key is ever typed, pasted or shown, and no client route takes one.
@app.get("/api/oauth/woocommerce/start")
def store_authorize_start(request: Request, site: str = ""):
    # `site`: the ADDRESS the client typed on the store card when we know
    # none (never a key). Pinned in the signed state; nothing is fetched here.
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    from agents import store_agent
    target = store_agent.store_target(client_id, site)
    if not target.get("site"):
        # store_no_site → the card asks for the address; store_needs_https /
        # store_bad_address → the card says why, with the field open
        return RedirectResponse(url=f"/dashboard/?connect_error={target.get('code') or 'store_no_site'}",
                                status_code=303)
    site = target["site"]
    base = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")
    nonce = secrets.token_urlsafe(24)
    store_agent.remember_pending(client_id, nonce)
    state = create_wc_auth_state(client_id, site, nonce)
    try:
        url = store_agent.authorize_url(site, state, f"{base}/api/store/wc-auth/return",
                                        f"{base}/api/store/wc-auth/callback")
    except ValueError:
        return RedirectResponse(url="/dashboard/?connect_error=store", status_code=303)
    return RedirectResponse(url=url, status_code=303)

@app.post("/api/store/wc-auth/callback")
async def store_authorize_callback(request: Request):
    # PUBLIC, server-to-server from the client's store. 200 ONLY when the key
    # is stored: any other answer makes WooCommerce delete the key it just
    # made. The body (it carries the key) is never logged or echoed.
    try:
        raw = await request.body()
        if len(raw) > 4096:
            return JSONResponse({"success": False}, status_code=400)
        body = json.loads(raw or b"{}")
    except Exception:
        return JSONResponse({"success": False}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"success": False}, status_code=400)
    pinned = verify_wc_auth_state(str(body.get("user_id") or ""))
    if not pinned:
        print("[store authorize] callback with an invalid or expired state — refused")
        return JSONResponse({"success": False}, status_code=403)
    client_id, site, nonce = pinned
    from agents import store_agent
    if deletion_guard.is_deleting(client_id) or not store_agent.consume_pending(client_id, nonce):
        print(f"[store authorize] client {client_id}: state already used or not ours — refused")
        return JSONResponse({"success": False}, status_code=403)
    result = await asyncio.to_thread(store_agent.connect_authorized, client_id, site, body)
    if not result.get("success"):
        return JSONResponse({"success": False, "code": result.get("code")}, status_code=400)
    try:
        log_activity(client_id, "store", "store_connected_one_click", {"verified": result.get("verified")}, {})
    except Exception:
        pass
    return JSONResponse({"success": True})

@app.get("/api/store/wc-auth/return")
def store_authorize_return(request: Request, success: str = "", user_id: str = ""):
    # The browser comes back here (success=1|0&user_id=<our state>). The
    # state is checked and then dropped from the address bar by the redirect.
    pinned = verify_wc_auth_state(user_id)
    if not pinned:
        return _wp_connect_redirect("/dashboard/?connect_error=store_expired")
    from agents import store_agent
    if success != "1":
        return _wp_connect_redirect("/dashboard/?connect_error=store_denied")
    if store_agent.is_connected(pinned[0]):
        return _wp_connect_redirect("/dashboard/?connected=store")
    return _wp_connect_redirect("/dashboard/?connect_error=store")

@app.post("/api/store/purchase/{token}")
async def store_purchase_record(token: str, request: Request):
    # PUBLIC: the purchase record tag in the client's Tag Manager (core/
    # store_purchases). Always 204 — a buyer's thank-you page never sees an
    # error, and a caller learns nothing. Order number / total / currency only.
    from core import store_purchases
    client_id = verify_store_purchase_token(token)
    if not client_id or deletion_guard.is_deleting(client_id):
        return Response(status_code=204)
    if not store_purchases.rate_ok(_request_ip(request)):
        return Response(status_code=204)
    try:
        raw = await request.body()
        payload = json.loads(raw) if raw and len(raw) <= store_purchases.MAX_BODY_BYTES else {}
    except Exception:
        payload = {}
    await asyncio.to_thread(store_purchases.record, client_id, payload)
    return Response(status_code=204)

class AdminStoreConnectRequest(BaseModel):
    client_id: int
    consumer_key: str = ""
    consumer_secret: str = ""
    site_url: str = ""
    use_website_connection: bool = False

@app.post("/api/admin/store/connect")
def admin_store_connect(req: AdminStoreConnectRequest, request: Request):
    # ADMIN FALLBACK ONLY (/admin/connections/): a read key the team has, or
    # the website connection. Never offered to clients. The key is never
    # echoed back or logged; a rejected key is not stored.
    _require_admin(request)
    from agents import store_agent
    if req.use_website_connection:
        result = store_agent.connect_with_site(req.client_id)
    else:
        result = store_agent.connect(req.client_id, req.consumer_key, req.consumer_secret, req.site_url)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result["code"], "message": result["error"]})
    try:
        log_activity(req.client_id, "store", "store_connected_by_admin", {"method": result.get("method")}, {})
    except Exception:
        pass
    return {"success": True, "data": result}

@app.post("/api/client/store/disconnect")
def client_store_disconnect(request: Request):
    # Deletes the stored store key (the website connection is untouched)
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    from agents import store_agent
    return {"success": True, "data": store_agent.disconnect(client_id)}

# ─── Voice recordings (core/voice_recordings) ───────────────────────────────

@app.get("/api/client/voice")
def client_voice_list(request: Request):
    client_id = _require_session(request)
    from core import voice_recordings as vr
    try:
        return {"success": True, "data": vr.for_agent(client_id) | {"recordings": vr.list_recordings(client_id)}}
    except Exception as e:
        print(f"[voice] client {client_id}: list failed: {type(e).__name__}")
        raise HTTPException(status_code=503, detail={"code": "storage", "message_he": vr.PLAIN_HE["storage"]})

@app.post("/api/client/voice/upload")
async def client_voice_upload(request: Request):
    # Raw body (no python-multipart in the image); name + duration in headers
    from urllib.parse import unquote
    from starlette.concurrency import run_in_threadpool
    from core import voice_recordings as vr
    client_id = _require_session(request)
    try:
        if int(request.headers.get("content-length") or 0) > vr.MAX_MB * 1024 * 1024:
            raise HTTPException(status_code=413, detail={"code": "too_big", "message_he": vr.PLAIN_HE["too_big"]})
    except ValueError:
        pass
    body = await request.body()
    name = unquote(request.headers.get("x-file-name") or "")
    try:
        row = await run_in_threadpool(vr.upload, client_id, name, body, request.headers.get("x-duration-seconds"))
    except vr.VoiceError as e:
        raise HTTPException(status_code=413 if e.code == "too_big" else 400,
                            detail={"code": e.code, "message_he": vr.PLAIN_HE.get(e.code, vr.PLAIN_HE["storage"])})
    except Exception as e:
        # The folder listing (file-count cap) could not be read
        print(f"[voice] client {client_id}: upload failed: {type(e).__name__}")
        raise HTTPException(status_code=503, detail={"code": "storage", "message_he": vr.PLAIN_HE["storage"]})
    _creative_state_changed(client_id)
    return {"success": True, "data": row}

class VoiceDeleteRequest(BaseModel):
    file_ids: list[str] = []
    all: bool = False
    delete_clone: bool = False

@app.post("/api/client/voice/delete")
def client_voice_delete(req: VoiceDeleteRequest, request: Request):
    client_id = _require_session(request)
    from core import voice_recordings as vr
    try:
        ids = [r["id"] for r in vr.list_recordings(client_id)] if req.all else req.file_ids
        result = vr.delete(client_id, ids)
    except Exception as e:
        print(f"[voice] client {client_id}: delete failed: {type(e).__name__}")
        raise HTTPException(status_code=503, detail={"code": "storage", "message_he": vr.PLAIN_HE["storage"]})
    if req.delete_clone:
        from agents.avatar_agent import delete_voice_clone
        clone = delete_voice_clone(client_id)
        if clone.get("success") is False:
            # The client asked to delete their voice: a failure is the TEAM's
            # job now (alert); the client reads only "the team is on it"
            alert("avatar_agent", [f"client {client_id}: asked to delete the voice clone but it was not "
                                   f"deleted ({clone.get('code', 'error')}) — delete it from their account by hand"])
        result["clone"] = {"success": clone.get("success"), "deleted": clone.get("deleted", False)}
    _creative_state_changed(client_id)
    return {"success": True, "data": result}

# ─── Presenter footage (core/avatar_footage) — RETIRED with HeyGen ──────────
# The footage card is gone from the dashboard (2026-10-31). GET still reads
# what was uploaded; POST create answers 410 with a plain line.

_FOOTAGE_HE = {
    "storage": "לא הצלחנו לקרוא את הסרטונים כרגע. ננסה שוב בעוד רגע.",
    "not_in_package": "הדמות המצולמת לא כלולה בחבילה הנוכחית שלך. אפשר לכתוב לי בצ'אט ואכין הצעה.",
    "missing_tool": "קודם מחברים את הכרטיס \"הדמות שבסרטונים\" — ואז יוצרים את הדמות.",
    "no_consent": "קודם מסמנים את האישור לשימוש בדמות בכרטיס \"הדמות שבסרטונים\".",
    "already_submitted": "הדמות כבר בתהליך יצירה. נעדכן אותך כשהיא מוכנה.",
    "provider_error": "היצירה לא הצליחה הפעם. הצוות קיבל התראה ויחזור אליך.",
    "retired": "כבר לא צריך סרטוני אימון — הדמות שלך נוצרת עכשיו מתמונה אחת. שולחים לי אותה בצ'אט עם כפתור ה-+.",
}

def _footage_refusal(code: str, message_he: str = "", status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code,
                         "message_he": message_he or _FOOTAGE_HE.get(code, _FOOTAGE_HE["provider_error"])})

@app.get("/api/client/avatar-footage")
def client_avatar_footage(request: Request):
    client_id = _require_session(request)
    from agents.avatar_agent import footage_view
    try:
        return {"success": True, "data": footage_view(client_id)}
    except Exception as e:
        print(f"[avatar_footage] client {client_id}: view failed: {type(e).__name__}")
        raise _footage_refusal("storage", status=503)

@app.post("/api/client/avatar-footage/create")
def client_avatar_footage_create(request: Request):
    # RETIRED 2026-10-31 with HeyGen: a filmed twin (training + consent
    # videos) is no longer made. The presenter is a character from ONE photo,
    # sent in the chat (create_presenter_from_photos). This route stays only
    # so an old open tab gets a plain answer instead of a 404.
    _require_session(request)
    raise _footage_refusal("retired", status=410)

# ─── Upload from the chat (core/chat_uploads) ───────────────────────────────
# One fixed-size chunk per request, forwarded straight into a Drive resumable
# session: no size limit of ours, memory bounded by one chunk, and no request
# near the ~300 s timeout. Picking from the client's own Google Drive / Google
# Photos is NOT here: it needs new OAuth scopes — a later verification round.

_CHAT_UPLOAD_STATUS = {"empty": 400, "bad_chunk": 400, "unsupported": 415, "archive": 415, "unsafe": 415,
                       "video_only": 415,
                       "too_big": 413, "expired": 410, "not_configured": 503, "storage": 503}

def _chat_upload_refused(e, client_id=None) -> HTTPException:
    from core import chat_uploads as cu
    from core import client_language
    return HTTPException(status_code=_CHAT_UPLOAD_STATUS.get(e.code, 400),
                         detail={"code": e.code, "message_he": cu.PLAIN_HE.get(e.code, cu.PLAIN_HE["storage"]),
                                 "message": cu.plain(e.code, client_language.of(client_id))})

@app.post("/api/client/chat-upload")
async def client_chat_upload(request: Request):
    # Raw body = ONE chunk; the name, total size, offset and the sealed
    # session token travel in headers (no python-multipart in the image)
    from urllib.parse import unquote
    from starlette.concurrency import run_in_threadpool
    from core import chat_uploads as cu
    client_id = _require_session(request)
    limit = cu.chunk_bytes()
    try:
        offset = int(request.headers.get("x-chunk-offset") or 0)
        total = int(request.headers.get("x-file-size") or 0)
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        raise _chat_upload_refused(cu.UploadRefused("bad_chunk"), client_id)
    if declared > limit:
        raise _chat_upload_refused(cu.UploadRefused("bad_chunk"), client_id)
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > limit:
            raise _chat_upload_refused(cu.UploadRefused("bad_chunk"), client_id)
    data = bytes(body)
    token = request.headers.get("x-upload-token") or ""
    try:
        if token:
            payload = cu.unseal(token, client_id)
            if not payload:
                raise cu.UploadRefused("expired")
        else:
            if offset != 0:
                raise cu.UploadRefused("bad_chunk")
            payload = await run_in_threadpool(
                cu.begin, client_id, cu.valid_persona(request.headers.get("x-persona") or ""),
                unquote(request.headers.get("x-file-name") or ""), total, data,
                request.headers.get("x-file-type") or "", request.headers.get("x-duration-seconds"),
                (request.headers.get("x-avatar-slot") or "").strip())
            token = cu.seal(payload, client_id)
        answer = await run_in_threadpool(cu.send, client_id, payload, offset, data)
    except cu.UploadRefused as e:
        raise _chat_upload_refused(e, client_id)
    out = {"token": token, "kind": payload["k"], "name": payload["n"], "done": answer["done"],
           "next_offset": answer.get("next_offset")}
    if answer["done"]:
        out["result"] = await run_in_threadpool(cu.finish, client_id, payload, answer.get("file") or {})
    return {"success": True, "data": out}

@app.post("/api/client/chat-upload/status")
async def client_chat_upload_status(request: Request):
    # The resume: how many bytes Drive holds for this session
    from starlette.concurrency import run_in_threadpool
    from core import chat_uploads as cu
    client_id = _require_session(request)
    payload = cu.unseal(request.headers.get("x-upload-token") or "", client_id)
    try:
        if not payload:
            raise cu.UploadRefused("expired")
        answer = await run_in_threadpool(cu.status, client_id, payload)
    except cu.UploadRefused as e:
        raise _chat_upload_refused(e, client_id)
    out = {"done": answer["done"], "next_offset": answer.get("next_offset"), "kind": payload["k"],
           "name": payload["n"]}
    if answer["done"]:
        out["result"] = await run_in_threadpool(cu.finish, client_id, payload, answer.get("file") or {})
    return {"success": True, "data": out}

@app.get("/api/avatar/scan", dependencies=_admin_only)
def avatar_scan():
    # Daily readiness scan (twin training takes days - clients get notified,
    # never left wondering)
    from agents.avatar_agent import run_readiness_scan
    try:
        return {"success": True, "data": run_readiness_scan()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/client/media-folder")
def client_media_folder(request: Request):
    """Session-gated: the client's own browsable Drive folder link (created +
    shared with their email on first ask). Plain `def`: Drive HTTP calls."""
    client_id = _require_session(request)
    from agents.media_agent import media_folder_status
    folder = media_folder_status(client_id)  # logs + alerts (throttled) with the fix
    if folder["status"] == "not_configured":
        raise HTTPException(status_code=503, detail={"code": "ERR_MEDIA_NOT_CONFIGURED"})
    if folder["status"] != "ok":
        raise HTTPException(status_code=503, detail={"code": "ERR_MEDIA_FOLDER_FAILED"})
    return {"success": True, "data": {"link": folder["link"]}}

# ─── The client's OWN leads (client_leads - NOT uallak's `leads` funnel) ─────
#
# See core/client_leads.py for the distinction. Everything here is scoped to
# the session's client_id, except the capture endpoint, which is public by
# necessity (it is called from a form on the client's own website).

@app.get("/api/client/leads")
def client_leads_list(request: Request, status: str = "", source: str = "",
                      q: str = "", days: int = 0):
    # Plain `def`: blocking Supabase reads
    client_id = _require_session(request)
    try:
        return {"success": True, "data": {
            "leads": client_leads_service.list_leads(
                client_id, status=status, source=source, query=q, days=days),
            "stats": client_leads_service.lead_stats(client_id),
            "statuses": list(client_leads_service.STATUSES),
            "sources": list(client_leads_service.SOURCES),
        }}
    except Exception as e:
        # The client_leads table may not exist yet (migration not run). An
        # honest empty state beats a broken section - the UI shows the
        # not-yet-configured message rather than an error.
        print(f"[client_leads] list failed for client {client_id}: {e}")
        raise HTTPException(status_code=503, detail={"code": "ERR_LEADS_UNAVAILABLE"})

class LeadStatusRequest(BaseModel):
    status: str  # new | contacted | qualified | won | lost

@app.post("/api/client/leads/{lead_id}/status")
def client_lead_set_status(lead_id: int, req: LeadStatusRequest, request: Request):
    client_id = _require_session(request)
    try:
        updated = client_leads_service.set_status(client_id, lead_id, req.status)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_STATUS"})
    if not updated:
        # Empty result = the row isn't this client's (or doesn't exist). Same
        # 404 either way, so a guessed id can't confirm another client's lead.
        raise HTTPException(status_code=404, detail={"code": "ERR_LEAD_NOT_FOUND"})
    return {"success": True, "data": updated}

class LeadNoteRequest(BaseModel):
    note: str = ""

@app.post("/api/client/leads/{lead_id}/note")
def client_lead_set_note(lead_id: int, req: LeadNoteRequest, request: Request):
    client_id = _require_session(request)
    updated = client_leads_service.set_note(client_id, lead_id, req.note)
    if not updated:
        raise HTTPException(status_code=404, detail={"code": "ERR_LEAD_NOT_FOUND"})
    return {"success": True, "data": updated}

@app.get("/api/client/lead-capture")
def client_lead_capture_setup(request: Request):
    """How this client's leads actually arrive, in the leads section.

    For a site WE built the honest answer is now "it's already connected" —
    website_agent wires the contact form at build time and the client never
    needs the token or the markup. The snippet stays in the response for the
    clients that genuinely need it (a site we don't manage), where the UI keeps
    it collapsed behind a developer toggle instead of showing everyone raw HTML.

    Site state is read from the activity log (lead_capture_summary), NOT by
    calling the client's site — this runs on a dashboard page load."""
    client_id = _require_session(request)
    token = create_lead_capture_token(client_id)
    base = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")
    url = f"{base}/api/leads/capture/{token}"

    try:
        from agents.website_agent import lead_capture_summary
        summary = lead_capture_summary(client_id)
    except Exception as e:
        # The panel is explanatory, not load-bearing: degrade to the manual
        # snippet rather than failing the request.
        print(f"[client_leads] lead-capture summary failed for client {client_id}: {e}")
        summary = {"site_connected": False, "managed_by_us": False,
                   "auto_wired": False, "page_link": ""}

    snippet = (
        f'<form action="{url}" method="post">\n'
        '  <input name="name" placeholder="שם">\n'
        '  <input name="phone" placeholder="טלפון">\n'
        '  <input name="email" placeholder="אימייל">\n'
        '  <textarea name="message" placeholder="במה נוכל לעזור?"></textarea>\n'
        '  <!-- optional: same-site https thank-you page to return to -->\n'
        '  <input type="hidden" name="redirect" value="https://YOUR-SITE/thanks">\n'
        '  <button type="submit">שליחה</button>\n'
        '</form>'
    )
    return {"success": True, "data": {
        "capture_url": url, "form_snippet": snippet,
        # auto_wired: our website agent already connected the client's contact
        # form — the UI says so instead of showing HTML nobody asked for.
        "auto_wired": summary["auto_wired"],
        "site_connected": summary["site_connected"],
        "managed_by_us": summary["managed_by_us"],
        "form_page_link": summary["page_link"],
    }}

# ─── Landing pages (client-facing, session-gated) ────────────────────────────
# Every client gets landing_pages.MAX_PAGES_PER_CLIENT included in their base
# package regardless of tier. The ceiling is enforced in core/landing_pages.py
# (server-side); the UI's own check is a courtesy, not the control.

def _landing_unavailable(client_id: int, error: Exception):
    print(f"[landing_pages] client {client_id}: {error}")
    raise HTTPException(status_code=503, detail={"code": "ERR_LANDING_UNAVAILABLE"})

@app.get("/api/client/landing-pages")
def client_landing_pages(request: Request):
    """The Landing Pages section: pages, live URLs (or DNS-pending state),
    per-page lead counts, and the domain card."""
    client_id = _require_session(request)
    try:
        from agents.landing_page_agent import dashboard_payload
        return {"success": True, "data": dashboard_payload(client_id)}
    except Exception as e:
        # Before the migration runs this is the honest state, same shape as the
        # leads section's own not-yet-provisioned answer.
        _landing_unavailable(client_id, e)

class LandingCreateRequest(BaseModel):
    title: str
    goal: str = ""       # which offer/campaign this page is for
    generate: bool = True

@app.post("/api/client/landing-pages")
def client_landing_create(req: LandingCreateRequest, request: Request, background_tasks: BackgroundTasks):
    # Plain `def`: an LLM copy call plus DB writes, all blocking.
    client_id = _require_session(request)
    from agents.landing_page_agent import create_page
    # The designed page and its card follow in the background (minutes)
    result = create_page(client_id, req.title, req.goal, req.generate, defer=background_tasks.add_task)
    if not result.get("success"):
        # The 3-page ceiling answers with its own code so the UI can offer the
        # "ask for another" path instead of showing a generic failure.
        raise HTTPException(status_code=400,
                            detail={"code": result.get("code", "ERR_LANDING_CREATE_FAILED"),
                                    "errors": result.get("errors", [])})
    return {"success": True, "data": result}

class LandingUpdateRequest(BaseModel):
    title: str = None
    goal: str = None
    content: dict = None
    contact: dict = None   # phone / whatsapp / store_url — validated in landing_pages.normalize_contact

@app.post("/api/client/landing-pages/{page_id}")
def client_landing_update(page_id: int, req: LandingUpdateRequest, request: Request):
    # An edit is a NEW version; what is live stays live until the client
    # approves the publish card this offers in the website agent's chat.
    client_id = _require_session(request)
    from core import landing_pages
    from agents.landing_page_agent import edited
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    result = landing_pages.update_page(client_id, page_id, fields)
    if not result.get("success"):
        raise HTTPException(status_code=400,
                            detail={"code": result.get("code", "ERR_LANDING_UPDATE_FAILED")})
    proposed = edited(client_id, page_id)
    return {"success": True, "data": result["page"], "card": proposed.get("card")}

@app.post("/api/client/landing-pages/{page_id}/publish")
def client_landing_publish(page_id: int, request: Request):
    # The button no longer publishes: it opens the approval card (preview +
    # approve) in the website agent's chat — the click there publishes.
    client_id = _require_session(request)
    from core import landing_pages
    from agents.landing_page_agent import propose_publish, PERSONA
    if not landing_pages.get_page(client_id, page_id):
        raise HTTPException(status_code=404, detail={"code": "ERR_LANDING_NOT_FOUND"})
    proposed = propose_publish(client_id, page_id)
    if not proposed.get("card"):
        raise HTTPException(status_code=400, detail={"code": "ERR_LANDING_PUBLISH_FAILED"})
    return {"success": True, "data": {"card": proposed["card"], "persona": PERSONA}}

@app.get("/api/client/landing-pages/{page_id}/versions")
def client_landing_versions(page_id: int, request: Request):
    client_id = _require_session(request)
    from core import landing_pages
    page = landing_pages.get_page(client_id, page_id)
    if not page:
        raise HTTPException(status_code=404, detail={"code": "ERR_LANDING_NOT_FOUND"})
    return {"success": True, "data": {
        "versions": landing_pages.list_versions(client_id, page_id),
        "current_version": page.get("current_version") or 0,
        "published_version": page.get("published_version") if page.get("status") == "published" else None}}

class LandingRevertRequest(BaseModel):
    version: int

@app.post("/api/client/landing-pages/{page_id}/revert")
def client_landing_revert(page_id: int, req: LandingRevertRequest, request: Request):
    # One tap: the tap IS the approval (it restores something the client
    # already approved or wrote).
    client_id = _require_session(request)
    from agents.landing_page_agent import revert_page
    result = revert_page(client_id, page_id, req.version)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code", "ERR_LANDING_REVERT_FAILED")})
    return {"success": True, "data": {"version": result.get("version"), "reverted_to": req.version,
                                      "live": result.get("page", {}).get("status") == "published"}}

@app.post("/api/client/landing-pages/{page_id}/unpublish")
def client_landing_unpublish(page_id: int, request: Request):
    client_id = _require_session(request)
    from agents.landing_page_agent import unpublish_page
    result = unpublish_page(client_id, page_id, by="client")
    if not result.get("success"):
        raise HTTPException(status_code=404, detail={"code": "ERR_LANDING_NOT_FOUND"})
    return {"success": True}

@app.get("/api/client/landing-pages/{page_id}/preview", include_in_schema=False)
def client_landing_preview(page_id: int, request: Request, version: int = 0):
    # The approval card's preview: the exact version, session-gated, never
    # indexed, no Tag Manager, and a form that cannot submit. The buttons
    # WORK — straight to tel: / wa.me / the store, uncounted — and a designed
    # page's own script runs, inside the same CSP sandbox as the live page
    # (it is served on our origin, next to the session: the sandbox's
    # opaque origin is what keeps its script away from the session).
    client_id = _require_session(request)
    from core import landing_pages
    page = landing_pages.get_page(client_id, page_id)
    if not page:
        raise HTTPException(status_code=404, detail={"code": "ERR_LANDING_NOT_FOUND"})
    visible = landing_pages.visible_of(client_id, page, version or page.get("current_version") or None)
    from agents.client_agent import get_client
    segment = landing_pages.client_slug(client_id, (get_client(client_id) or {}).get("business_name", ""))
    html_text = landing_pages.render_page(
        page, "#", str(request.url.replace(query="")), visible=visible,
        business_name=_lp_business(client_id),
        links=_lp_preview_links(segment, page["slug"], visible),
        preview=True)
    return HTMLResponse(html_text, headers=landing_pages.page_headers(preview=True))

class LandingRegenerateRequest(BaseModel):
    feedback: str = ""   # the client's own words on what to change

@app.post("/api/client/landing-pages/{page_id}/regenerate")
def client_landing_regenerate(page_id: int, req: LandingRegenerateRequest, request: Request,
                              background_tasks: BackgroundTasks):
    client_id = _require_session(request)
    from agents.landing_page_agent import regenerate_copy
    result = regenerate_copy(client_id, page_id, req.feedback, defer=background_tasks.add_task)
    if not result.get("success"):
        raise HTTPException(status_code=400,
                            detail={"code": result.get("code", "ERR_LANDING_COPY_FAILED")})
    return {"success": True, "data": result["page"], "designing": bool(result.get("designing"))}

@app.delete("/api/client/landing-pages/{page_id}")
def client_landing_delete(page_id: int, request: Request):
    client_id = _require_session(request)
    from core import landing_pages
    if not landing_pages.delete_page(client_id, page_id):
        raise HTTPException(status_code=404, detail={"code": "ERR_LANDING_NOT_FOUND"})
    return {"success": True}

class LandingExtraRequest(BaseModel):
    reason: str = ""

@app.post("/api/client/landing-pages/request-extra")
def client_landing_request_extra(req: LandingExtraRequest, request: Request):
    # A 4th page is NOT auto-created and NOT auto-priced — this records the
    # request, alerts Johnny, and tells the client a human is looking at it.
    client_id = _require_session(request)
    from agents.landing_page_agent import request_extra_page
    return {"success": True, "data": request_extra_page(client_id, req.reason)}

class LandingDomainRequest(BaseModel):
    hostname: str        # e.g. lp.theirbusiness.co.il

@app.post("/api/client/landing-domain")
def client_landing_domain_request(req: LandingDomainRequest, request: Request):
    client_id = _require_session(request)
    from agents.landing_page_agent import request_domain
    result = request_domain(client_id, req.hostname)
    if not result.get("success"):
        raise HTTPException(status_code=400,
                            detail={"code": result.get("code", "ERR_LANDING_BAD_HOSTNAME")})
    return {"success": True, "data": result}

@app.post("/api/client/landing-domain/verify")
def client_landing_domain_verify(request: Request):
    # Client-triggered "I've added the record" check. Reports the result into
    # the dashboard chat either way — including saying when the remaining work
    # is on OUR side, so nobody is sent to re-check a correct record.
    client_id = _require_session(request)
    from agents.landing_page_agent import verify_domain
    result = verify_domain(client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400,
                            detail={"code": result.get("code", "ERR_LANDING_NO_DOMAIN")})
    return {"success": True, "data": result}

class AdminLandingCreateRequest(BaseModel):
    client_id: int
    title: str
    goal: str = ""
    generate: bool = True

@app.post("/api/landing-pages/admin/create", dependencies=_admin_only)
def admin_landing_create(req: AdminLandingCreateRequest, background_tasks: BackgroundTasks):
    # Johnny's path for creating a page on a client's behalf — including the
    # 4th page AFTER he has made the pricing decision. It goes through the same
    # ceiling check, so granting an extra page is a deliberate act (raise the
    # client's allowance or delete an unused page), never an accident.
    from agents.landing_page_agent import create_page
    result = create_page(req.client_id, req.title, req.goal, req.generate, defer=background_tasks.add_task)
    if not result.get("success"):
        raise HTTPException(status_code=400,
                            detail={"code": result.get("code", "ERR_LANDING_CREATE_FAILED"),
                                    "errors": result.get("errors", [])})
    return {"success": True, "data": result}

class TeamRequestLandingRequest(BaseModel):
    client_id: int
    title: str = ""
    goal: str = ""        # default: the request's own words
    dry_run: bool = True  # show the request first; nothing changes

@app.post("/api/team-requests/{request_id}/fulfil-landing", dependencies=_admin_only)
def admin_fulfil_landing_request(request_id: int, req: TeamRequestLandingRequest,
                                 background_tasks: BackgroundTasks):
    # A team request that asked for a landing page before the chat could build
    # one (request #6, client 27): the draft is built with THE builder in the
    # request's own thread, the request is marked handled by the system (never
    # deleted), and the client publishes from the preview card — never here.
    from agents.landing_page_agent import fulfil_team_request
    if not req.dry_run and not req.title.strip():
        raise HTTPException(status_code=400, detail={"code": "ERR_TITLE_REQUIRED"})
    result = fulfil_team_request(req.client_id, request_id, req.title, req.goal, dry_run=req.dry_run,
                                 defer=background_tasks.add_task)
    if not result.get("success"):
        raise HTTPException(status_code=404 if result.get("code") == "ERR_REQUEST_NOT_FOUND" else 400,
                            detail={k: result.get(k) for k in ("code", "page_id", "topic", "request") if k in result})
    return {"success": True, "data": result}

@app.post("/api/leads/capture/{token}")
async def public_lead_capture(token: str, request: Request,
                              background_tasks: BackgroundTasks):
    """PUBLIC. A form on the client's own site posts a lead here; the signed
    token in the path says which client it belongs to (it grants nothing else
    - see core/session.create_lead_capture_token).

    Accepts JSON or a classic form post, and always answers 200 for anything
    well-signed: a real customer filling in a contact form must never be shown
    an error because of a cap or a validation rule on our side. Whether the
    row was actually stored is in the response body, for callers that care."""
    client_id = verify_lead_capture_token(token)
    if not client_id:
        raise HTTPException(status_code=404, detail={"code": "ERR_INVALID_CAPTURE_TOKEN"})
    if deletion_guard.is_deleting(client_id):
        # Same 200 contract as a capped submit: the customer never sees an
        # error, nothing is stored for a client being deleted
        return {"success": True, "stored": False}

    # Body parsed by hand rather than with request.form(): Starlette's form
    # parsing asserts on `python-multipart`, which is NOT in requirements.txt,
    # so request.form() would raise on a plain urlencoded post - the exact
    # shape a <form method="post"> sends. Parsing urlencoded ourselves keeps
    # the classic HTML form working with no new dependency. multipart/form-data
    # (a form with a file input) is therefore NOT supported - documented in
    # HANDOFF-client-dashboard-nav.md, and no contact form needs it.
    from urllib.parse import parse_qs

    payload = {}
    content_type = (request.headers.get("content-type") or "").lower()
    try:
        raw = await request.body()
        if "application/json" in content_type:
            payload = json.loads(raw or b"{}")
        elif "application/x-www-form-urlencoded" in content_type:
            payload = {key: values[0] for key, values
                       in parse_qs(raw.decode("utf-8", "replace")).items() if values}
        elif raw:
            payload = json.loads(raw)  # no/odd content-type but a JSON body
    except Exception as e:
        print(f"[lead_capture] client {client_id}: unreadable body ({e})")

    if not isinstance(payload, dict):
        payload = {}

    referer = request.headers.get("referer", "")
    # Our own landing pages' forms carry a honeypot, a signed render time and
    # a per-IP limit (core/landing_tracking). A dropped submit is answered
    # exactly like a stored one, so a bot learns nothing.
    from core import landing_tracking
    landing_submit = landing_tracking.is_landing_submit(payload)

    def _redirect_ok(target_url: str) -> bool:
        # Same host as the Referer (any site's form) — or, for OUR landing
        # forms, back to one of THIS client's pages: a page served in the CSP
        # sandbox has an opaque origin and may send no usable Referer.
        from urllib.parse import urlparse
        target, origin = urlparse(target_url), urlparse(referer)
        if target.scheme == "https" and target.netloc and target.netloc == origin.netloc:
            return True
        return landing_submit and landing_tracking.redirect_allowed(client_id, target_url)

    if landing_submit:
        spam = landing_tracking.spam_reason(client_id, payload, _request_ip(request))
        payload = landing_tracking.clean_payload(payload)
        if spam:
            print(f"[lead_capture] client {client_id}: landing submit dropped ({spam})")
            redirect_to = str(payload.get("redirect") or "").strip()
            if redirect_to and _redirect_ok(redirect_to):
                return RedirectResponse(url=redirect_to, status_code=303)
            return {"success": True, "stored": True}
    payload.setdefault("source_detail", referer)
    result = client_leads_service.capture_lead(
        client_id, payload, source=str(payload.get("source") or "website_form"))

    # OPT-IN external CRM push, AFTER the lead is safely stored and after this
    # response is sent. A background task (never inline) because the customer is
    # waiting on this request: a slow or broken CRM must not delay a form submit,
    # and our row is the record either way. Clients with no CRM connected return
    # immediately from sync_lead_safe — for them nothing changes at all.
    if result.get("stored") and result.get("id"):
        from agents.crm_agent import sync_lead_safe
        background_tasks.add_task(sync_lead_safe, client_id, result["id"])

    # A plain <form method="post"> navigates the browser to whatever this
    # returns, so a thank-you page is how the customer gets back to the site.
    # The target is accepted ONLY when it is https and on the SAME HOST the
    # form was submitted from - an unauthenticated public endpoint that
    # redirects anywhere a caller names is an open redirect, and this one
    # would sit on the client's own domain.
    redirect_to = str(payload.get("redirect") or "").strip()
    if redirect_to:
        if _redirect_ok(redirect_to):
            return RedirectResponse(url=redirect_to, status_code=303)
        from urllib.parse import urlparse
        print(f"[lead_capture] client {client_id}: ignored off-site redirect "
              f"{redirect_to[:120]!r} (referer host {urlparse(referer).netloc!r})")

    return {"success": True, "stored": result["stored"]}

# ─── External CRM (client-owned, opt-in) ─────────────────────────────────────
# Session-gated client self-service, same shape as /api/website/connect and
# /api/media/connect: the client pastes a credential for an account THEY own.
# Plain `def` throughout — every one of these makes a blocking HTTP call.

@app.get("/api/client/crm")
def client_crm_status(request: Request):
    client_id = _require_session(request)
    from agents.crm_agent import get_status
    return {"success": True, "data": get_status(client_id)}

class CRMConnectRequest(BaseModel):
    vendor: str          # a key from crm_service.VENDORS
    credential: str      # HubSpot private-app token / Pipedrive API token
    extra: str = ""      # vendor-specific second field (Pipedrive company domain)

@app.post("/api/client/crm/connect")
def client_crm_connect(req: CRMConnectRequest, request: Request):
    # The credential is verified against the live CRM before it is stored, so a
    # typo fails here rather than silently on the client's first real lead.
    client_id = _require_session(request)
    from agents.crm_agent import connect
    result = connect(client_id, req.vendor, req.credential, req.extra)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "connect failed"))
    return {"success": True, "data": result}

@app.post("/api/client/crm/disconnect")
def client_crm_disconnect(request: Request):
    client_id = _require_session(request)
    from agents.crm_agent import disconnect
    return {"success": True, "data": disconnect(client_id)}

@app.get("/api/crm/retry-syncs", dependencies=_admin_only)
def crm_retry_syncs():
    # Cron. Re-pushes leads whose CRM sync failed, up to MAX_SYNC_ATTEMPTS.
    # Never touches leads that were never attempted — see crm_agent.
    from agents.crm_agent import retry_failed_syncs
    return {"success": True, "data": retry_failed_syncs()}

# ─── Personal area + human support ───────────────────────────────────────────

@app.get("/api/client/account")
def client_account(request: Request):
    """Everything the אזור אישי section shows about the account itself. The
    business/contact fields already exist on the clients row (they are
    collected at checkout) - they had simply never been shown back to the
    client, who is the person they describe."""
    client_id = _require_session(request)
    client = get_client(client_id)
    if not client:
        raise HTTPException(status_code=401, detail="Not authenticated")
    sub = _client_subscription_info(client_id)
    return {"success": True, "data": {
        "business": {
            "business_name": client.get("business_name") or "",
            "business_tax_id": client.get("business_tax_id") or "",
            "address": client.get("address") or "",
        },
        "contact": {
            "name": client.get("name") or "",
            "email": client.get("email") or "",
            "phone": client.get("phone") or "",
        },
        "subscription": {
            "package": client.get("package") or "",
            "status": client.get("status") or "",
            "client_since": client.get("created_at"),
            "monthly_fee": sub["monthly_fee"],
            "setup_fee": sub["setup_fee"],
            "has_live_subscription": bool(sub["subscription_id"]),
        },
        # platform + status only, never the stored credentials
        "connections": [{"platform": a.get("platform"), "status": a.get("status")}
                        for a in get_accounts(client_id)],
    }}

@app.get("/api/client/support")
def client_support(request: Request):
    """The human rep's WhatsApp number, read from the SAME app_settings value
    the admin dashboard edits (admin_service.DEFAULT_SETTINGS['whatsapp_number'])
    - so changing it in one place changes it everywhere. Deliberately not a
    second constant: the landing page's hardcoded wa.me links are the existing
    duplicate, and this endpoint is what lets the dashboard avoid becoming a
    third one."""
    _require_session(request)
    # Falls back to the in-code default when app_settings is unreadable
    number = admin_service.support_whatsapp_number()
    return {"success": True, "data": {
        "whatsapp_number": number,
        "whatsapp_link": client_leads_service.whatsapp_link(number),
    }}

# ─── Media assets hub ────────────────────────────────────────────────────────

# Every asset any agent has ever produced for a client is ALREADY recorded as a
# client_activity row carrying result.file_id + result.link. This is the index;
# the files themselves live in the client's Drive folder (shared read-only with
# them on first touch). Nothing here duplicates storage - it reads what the
# generating agents already wrote.
_MEDIA_ASSET_KINDS = {
    # action_type (written by the agent named in the comment) -> UI kind
    "media_image_created":       "image",     # media_agent
    "media_video_created":       "video",     # media_agent
    "avatar_video_created":      "avatar",    # avatar_agent
    "media_filming_kit_created": "script",    # media_agent
    "content_doc_created":       "document",  # content_docs_agent
}

def _client_media_assets(client_id: int, limit: int = 1000) -> list:
    """Queries client_activity by action_type rather than paging get_activity():
    the hub promises EVERYTHING ever created, and a client with a busy activity
    feed would otherwise have their oldest media fall off the end of a generic
    'last N rows' read."""
    try:
        rows = (db.table("client_activity").select("*")
                .eq("client_id", client_id)
                .in_("action_type", list(_MEDIA_ASSET_KINDS))
                .order("created_at", desc=True)
                .limit(limit).execute().data or [])
    except Exception as e:
        print(f"[media_assets] activity query failed for client {client_id}: {e}")
        return []

    assets = []
    for entry in rows:
        kind = _MEDIA_ASSET_KINDS.get(entry.get("action_type"))
        if not kind:
            continue
        details = entry.get("details") or {}
        result = entry.get("result") or {}
        link = result.get("link") or ""
        # An asset row with no Drive link is one whose upload failed after
        # generation (the agents alert on that path and keep the activity row).
        # Show it, flagged - hiding it would make the hub quietly incomplete.
        assets.append({
            "id": entry.get("id"),
            "kind": kind,
            "created_at": entry.get("created_at"),
            "platform": details.get("platform") or "",
            "title": (details.get("title") or details.get("topic")
                      or details.get("brief") or details.get("script_preview") or ""),
            "link": link,
            "available": bool(link),
            "duration_seconds": details.get("duration_seconds"),
            # Lets the Media tab merge this index with the live Drive listing
            # (core/drive_mirror) without showing the same file twice
            "file_id": result.get("file_id") or details.get("file_id") or "",
        })
    return assets


# ─── Drive mirror (core/drive_mirror.py) — the client's folder, listed live ───
# Plain `def`: Drive HTTP calls. The folder is always resolved server-side from
# the session's client id; a folder id from the browser is only ever used
# after drive_mirror proves it sits inside that client's own folder.

def _drive_mirror_response(client_id: int, folder: str, page_token: str, page: int,
                           refresh: bool) -> dict:
    from core import drive_mirror
    if page_token and not drive_mirror.page_allowed(page):
        return {"success": True, "data": {"exists": True, "folder_id": folder, "folders": [],
                                          "files": [], "next_page_token": "", "truncated": True}}
    try:
        data = drive_mirror.list_folder(client_id, folder_id=folder.strip(),
                                        page_token=page_token.strip(), refresh=refresh)
    except drive_mirror.NotInClientFolder:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_IN_CLIENT_FOLDER"})
    from core import drive_download
    # The proxy's per-file cap, so the UI can offer "Open in Drive" up front
    # instead of a download that would be refused
    data = {**data, "download_max_mb": drive_download.max_bytes() // (1024 * 1024)}
    return {"success": True, "data": data}

def _drive_thumb_response(client_id: int, file_id: str) -> Response:
    from core import drive_mirror
    try:
        content, content_type = drive_mirror.thumbnail(client_id, file_id)
    except drive_mirror.NotInClientFolder:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_IN_CLIENT_FOLDER"})
    except Exception as e:
        print(f"[drive_mirror] thumbnail {file_id} for client {client_id} failed: {e}")
        raise HTTPException(status_code=404, detail={"code": "ERR_NO_THUMBNAIL"})
    return Response(content=content, media_type=content_type,
                    headers={"Cache-Control": f"private, max-age={drive_mirror.THUMB_CACHE_SECONDS}"})

# Preview + direct download (core/drive_download.py). ?check=1 runs every check
# (ownership, size, rate) and answers JSON, so the page can show a calm message
# BEFORE starting a download; without it the file streams as an attachment
# (?inline=1: raster images only, for the lightbox's fallback). The file id is
# re-verified against the session's client folder on every call. Videos and
# files over the cap are served by Drive, never by us — same rule for the
# admin route: the check says open_in_drive (200, not an error) and a direct
# request is redirected to the file in Drive.
_DRIVE_LINK_RE = re.compile(r"^https://(drive|docs)\.google\.com/")

def _drive_file_response(client_id: int, file_id: str, request: Request, by: str):
    from core import drive_download as dl
    inline = request.query_params.get("inline") == "1"
    check = request.query_params.get("check") == "1"
    fmt = "office" if request.query_params.get("format") == "office" else "pdf"
    try:
        plan = dl.plan(client_id, file_id, inline=inline, fmt=fmt)
        if check:
            dl.check_rate(f"{by}:{client_id}")
            return {"success": True, "data": {"ok": True, "filename": plan["filename"],
                                              "size": plan["size"], "max_mb": plan["max_mb"]}}
        body = dl.open_stream(plan, client_id, by)
    except dl.OpenInDrive as e:
        if not check and _DRIVE_LINK_RE.match(e.web_view_link):
            return RedirectResponse(e.web_view_link, status_code=303)
        return {"success": True, "data": e.as_data()}
    except dl.DownloadRefused as e:
        if inline:
            return Response(status_code=e.status)   # an <img> just falls back
        raise HTTPException(status_code=e.status, detail={"code": e.code, **e.extra})
    return StreamingResponse(body, media_type=plan["send_mime"], headers=dl.response_headers(plan))

@app.get("/api/client/media-drive/file/{file_id}")
def client_media_drive_file(file_id: str, request: Request):
    client_id = _require_session(request)
    by = "admin" if _admin_view_client(request) is not None else "client"
    return _drive_file_response(client_id, file_id, request, by)

@app.get("/api/admin/control-room/{client_id}/media-drive/file/{file_id}")
def admin_media_drive_file(client_id: int, file_id: str, request: Request):
    _require_admin(request)
    return _drive_file_response(client_id, file_id, request, "admin")

@app.get("/api/client/media-drive")
def client_media_drive(request: Request, folder: str = "", page_token: str = "",
                       page: int = 0, refresh: bool = False):
    return _drive_mirror_response(_require_session(request), folder, page_token, page, refresh)

@app.get("/api/client/media-drive/thumb/{file_id}")
def client_media_drive_thumb(file_id: str, request: Request):
    return _drive_thumb_response(_require_session(request), file_id)

# ─── Media tab library (core/media_library.py, 2026-11-11, docs/MEDIA-TAB.md) ──
# The whole tree, searched by THE matcher the agents' find_media_file uses
# (core/media_search). Plain `def`: Drive HTTP calls.

@app.get("/api/client/media-library")
def client_media_library(request: Request, q: str = "", kind: str = "", folder: str = "*",
                         sort: str = "newest", offset: int = 0, limit: int = 60, refresh: bool = False,
                         since: str = ""):
    client_id = _require_session(request)
    from core import media_library
    # `since` (the previous visit, from the seen stamp) only decides which
    # badges say "new" — a UI hint, never an authority
    since = since if re.fullmatch(r"[0-9T:\.\-+Z]{0,40}", since or "") else ""
    data = media_library.view(client_id, q=q, kind=kind, folder=folder, sort=sort, offset=offset,
                              limit=limit, refresh=refresh, since=since)
    return {"success": True, "data": data}

@app.post("/api/client/media-library/seen")
def client_media_library_seen(request: Request):
    # Stamps this visit and returns the previous one, for the "new" badges.
    client_id = _require_session(request)
    from core import media_library
    return {"success": True, "data": {"previous": media_library.mark_seen(client_id)}}

def _media_play_response(client_id: int, file_id: str, request: Request, by: str):
    from core import drive_download as dl
    try:
        plan = dl.plan_play(client_id, file_id)
        try:
            start, end = dl.parse_range(request.headers.get("range", ""), plan["size"])
        except ValueError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{plan['size']}"})
        body = dl.open_play_stream(plan, client_id, start, end, by)
    except dl.OpenInDrive as e:
        return {"success": True, "data": e.as_data()}
    except dl.DownloadRefused as e:
        return Response(status_code=e.status)
    return StreamingResponse(body, status_code=206, media_type=plan["send_mime"],
                             headers=dl.play_headers(plan, start, end))

@app.get("/api/client/media-drive/play/{file_id}")
def client_media_play(file_id: str, request: Request):
    client_id = _require_session(request)
    by = "admin" if _admin_view_client(request) is not None else "client"
    return _media_play_response(client_id, file_id, request, by)

class MediaSendRequest(BaseModel):
    target: str
    drive_file_ids: list

@app.post("/api/client/media/send")
def client_media_send(req: MediaSendRequest, request: Request):
    # The Media tab's multi-select (and a tile's YouTube button): opens the
    # approval card in the media chat — ONE card for the batch. Nothing is
    # sent until the client approves it (core/agent_actions validates every
    # file: their own folder, a video).
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    ids = [str(i).strip() for i in (req.drive_file_ids or [])][:10]
    if not ids or not all(re.fullmatch(r"[A-Za-z0-9_-]{10,200}", i) for i in ids) \
            or req.target not in ("tiktok", "youtube"):
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_REQUEST"})
    from core import agent_actions, client_state
    client = agent_actions._client(client_id)
    lang = agent_actions._lang(client_id)
    if req.target == "youtube":
        if len(ids) != 1:
            raise HTTPException(status_code=400, detail={"code": "ERR_ONE_AT_A_TIME"})
        raw, by_code = {"name": "publish_youtube_from_media", "params": {"drive_file_id": ids[0]}}, False
    elif len(ids) == 1:
        raw, by_code = {"name": "send_tiktok_to_inbox", "params": {"drive_file_id": ids[0]}}, False
    else:
        raw, by_code = {"name": "send_tiktok_batch", "params": {"drive_file_ids": ids}}, True
    try:
        state = client_state.snapshot(client_id) or {}
    except Exception:
        state = {}
    # These files, as the snapshot would list them (propose re-proves each:
    # own folder + video + size) — so "in the plan / connected" is still checked
    media = state.get("media_folder") or {}
    state = {**state, "media_folder": {**media, "videos": [
        {"drive_file_id": i, "uploadable": True, "tiktok_uploadable": True} for i in ids]}}
    if req.target == "tiktok":
        possible = agent_actions._tiktok_send_possible(state, client)
    else:
        possible = agent_actions.ACTIONS[raw["name"]]["available"](state, client)
    if not possible:
        result = {"error": "not_available"}
    else:
        # A code-opened batch has no model-facing availability of its own (state=None)
        result = agent_actions.propose(client_id, "client_chat", "media", raw,
                                       state=None if by_code else state, client=client,
                                       context={"language": lang, "message": "", "persona": "media"},
                                       by_code=by_code)
    data = {"persona": "media", "card": result.get("card"),
            "notice": result.get("notice") or result.get("clarify") or result.get("refuse") or "",
            "error": "" if result.get("card") else (result.get("error") or "not_offered")}
    if data["notice"]:
        from agents.client_agent import log_communication
        from agents.support_agent import persona_channel
        log_communication(client_id, "outbound", persona_channel("media"), data["notice"])
    from core import media_library
    media_library.forget(client_id)
    return {"success": True, "data": data}

class ClientAddLinkRequest(BaseModel):
    link: str = ""

def _client_link_answer(client_id: int, fn) -> dict:
    from core import drive_pull
    try:
        out = fn()
    except drive_pull.PullRefused as e:
        return {"success": False, "data": {"code": e.code, "share_with": getattr(e, "share_with", "")}}
    except Exception as e:
        print(f"[media add-link] client {client_id}: {type(e).__name__}")
        return {"success": False, "data": {"code": "drive_trouble", "share_with": ""}}
    from core import media_library
    media_library.forget(client_id)
    if isinstance(out, dict) and out.get("already_in_folder"):
        # The link IS a file already in their folder: say so, the tab reloads
        # it from Drive (drive_pull dropped the cached listing)
        return {"success": True, "data": {"already_in_folder": True,
                                          "name": (out.get("source") or {}).get("name", ""),
                                          "folder": out.get("folder", "")}}
    job = (out or {}).get("job") if isinstance(out, dict) and "job" in out else out
    return {"success": True, "data": {"job": _client_job(job or {})}}

def _client_job(job: dict) -> dict:
    # The client sees names + a status CODE (the tab words it in their
    # language), never the admin's Hebrew labels or Drive ids
    return {"id": job.get("id", ""), "status": job.get("status", ""), "total": job.get("total", 0),
            "counts": job.get("counts") or {}, "source_name": (job.get("source") or {}).get("name", ""),
            "files": [{"name": f.get("name"), "status": f.get("status"), "folder": f.get("folder", "")}
                      for f in (job.get("files") or [])[:200]]}

@app.post("/api/client/media/add-link")
def client_media_add_link(req: ClientAddLinkRequest, request: Request):
    # The Media tab's "add by link": a Drive file / folder link → copied INSIDE
    # Drive into the client's own folder (core/drive_pull.add_by_link,
    # for_client: never from our own Shared Drive). A link we can't open →
    # code not_shared + the address to share with. Plain `def`: Drive calls.
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    from core import drive_pull, drive_storage
    if drive_storage.location(client_id).get("kind") != drive_storage.SHARED:
        return {"success": False, "data": {"code": "client_drive", "share_with": ""}}
    return _client_link_answer(client_id, lambda: drive_pull.add_by_link(
        client_id, req.link[:2000], who="client_media_tab", for_client=True))

@app.post("/api/client/media/add-link/step")
def client_media_add_link_step(request: Request):
    # The tab's poll while a copy runs: moves it a little, returns it
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    from core import drive_pull
    return _client_link_answer(client_id, lambda: drive_pull.step(client_id, 15))

# ─── Connected Drive folders: the client's own pool of real assets ──────────
# core/drive_folders + core/drive_assets, docs/DRIVE-FOLDERS.md. The client
# shares a folder with our service account and pastes its link — no OAuth, no
# new scope. Every failure is ONE Hebrew line saying exactly what to do.

class DriveFolderLinkRequest(BaseModel):
    link: str = ""

class DriveFolderConnectRequest(BaseModel):
    link: str = ""
    role: str = ""

class DriveFolderRoleRequest(BaseModel):
    role: str = ""

class DriveFolderExcludeRequest(BaseModel):
    excluded: bool = True

def _drive_folders_view(client_id: int) -> dict:
    from core import drive_assets, drive_backup, drive_folders
    rows = drive_folders.load(client_id)
    return {"folders": drive_folders.tree(client_id, rows), "index": drive_assets.view_state(client_id),
            "share_with": drive_folders.share_with(),
            # where the system keeps the client's backup — or, plainly, that it has nowhere to
            "backup": drive_backup.view(client_id, rows),
            "roles": [{"role": r, "text": drive_folders.ROLE_TEXT[r], "access": drive_folders.access_for(r)}
                      for r in drive_folders.ROLES]}

def _drive_folder_call(fn):
    from core import drive_folders
    try:
        return {"success": True, "data": fn()}
    except drive_folders.FolderError as e:
        return {"success": False, "data": {"code": e.code, "text": e.text, **(e.extra or {}),
                                           "share_with": drive_folders.share_with()}}

def _drive_folders_write(request: Request, client_id: int) -> int:
    # Writes are refused in the staff (read-only) view
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    return client_id

@app.get("/api/client/drive-folders")
def client_drive_folders(request: Request):
    # The settings section: every connected folder with its subfolder tree,
    # counts, roles and the index state (a plain Hebrew line, never a stall)
    client_id = _require_session(request)
    return {"success": True, "data": _drive_folders_view(client_id)}

@app.post("/api/client/drive-folders/preview")
def client_drive_folders_preview(req: DriveFolderLinkRequest, request: Request):
    # Step 1: read the pasted folder, infer its role — NOTHING is saved
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_folders
    return _drive_folder_call(lambda: drive_folders.preview(client_id, req.link[:2000]))

@app.post("/api/client/drive-folders/connect")
def client_drive_folders_connect(req: DriveFolderConnectRequest, request: Request):
    # Step 2: the client confirmed the role; access verified again, then saved
    # and its first index run queued (the page's poll moves it)
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_assets, drive_folders

    def connect():
        record = drive_folders.confirm(client_id, req.link[:2000], req.role, by="client")
        drive_assets.request(client_id, "add", [record["id"]])
        return _drive_folders_view(client_id)
    return _drive_folder_call(connect)

@app.post("/api/client/drive-folders/{connection_id}/role")
def client_drive_folders_role(connection_id: str, req: DriveFolderRoleRequest, request: Request):
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_folders
    return _drive_folder_call(lambda: (drive_folders.set_role(client_id, connection_id, req.role),
                                       _drive_folders_view(client_id))[1])

@app.post("/api/client/drive-folders/{connection_id}/exclude")
def client_drive_folders_exclude(connection_id: str, req: DriveFolderExcludeRequest, request: Request):
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_folders
    return _drive_folder_call(lambda: (drive_folders.set_excluded(client_id, connection_id, req.excluded),
                                       _drive_folders_view(client_id))[1])

@app.post("/api/client/drive-folders/{connection_id}/disconnect")
def client_drive_folders_disconnect(connection_id: str, request: Request):
    # Nothing in the client's Drive is touched: the link and its index go
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_assets, drive_folders

    def disconnect():
        drive_folders.disconnect(client_id, connection_id)
        drive_assets.forget_root(client_id, connection_id)
        return _drive_folders_view(client_id)
    return _drive_folder_call(disconnect)

@app.post("/api/client/drive-folders/reindex")
def client_drive_folders_reindex(request: Request):
    # "Re-index now": new / changed files, then the next older ones (newest
    # first), inside the free allowance
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_assets
    return _drive_folder_call(lambda: (drive_assets.request(client_id, "manual"), _drive_folders_view(client_id))[1])

@app.post("/api/client/drive-folders/step")
def client_drive_folders_step(request: Request):
    # The section's poll while a run is queued/running: moves it ≤ 20 s.
    # Plain `def`: Drive and model calls.
    client_id = _drive_folders_write(request, _require_session(request))
    from core import drive_assets
    drive_assets.step(client_id, 20)
    return {"success": True, "data": _drive_folders_view(client_id)}

# ─── Media library (core/media_inventory, docs/MEDIA-LIBRARY.md) ────────────
# Every media item the system knows about, with full delete: "index" removes
# it from the index (the file stays), "file" deletes the file from Drive too.
class MediaInventorySelection(BaseModel):
    ids: list = []
    filter: dict = None
    mode: str = "index"
    exclude: list = []     # with `filter`: the items unchecked after "select all"

def _media_inventory_filter(request: Request) -> dict:
    keys = ("source", "folder", "usage", "date_from", "date_to", "size_min_mb", "size_max_mb", "older_than_days", "q",
            "pulled_duplicate")
    return {k: request.query_params.get(k, "") for k in keys}

@app.get("/api/client/media-inventory")
def client_media_inventory(request: Request, sort: str = "newest", offset: int = 0, limit: int = 60, refresh: int = 0):
    client_id = _require_session(request)
    from core import media_inventory
    return {"success": True, "data": media_inventory.view(client_id, _media_inventory_filter(request), sort,
                                                           offset, min(max(limit, 1), 200), bool(refresh))}

# ─── The client's media library: music, voices, sounds (core/audio_library, 2026-12-07) ──
# His own shelves only (the client comes from the session). Plain `def`: the store is a blocking read.

@app.get("/api/client/audio-library")
def client_audio_library(request: Request):
    client_id = _require_session(request)
    from core import audio_library
    return {"success": True, "data": audio_library.view(client_id)}

class AudioLibraryRenameRequest(BaseModel):
    id: str
    name: str

@app.post("/api/client/audio-library/rename")
def client_audio_library_rename(req: AudioLibraryRenameRequest, request: Request):
    client_id = _require_session(request)
    from core import audio_library
    try:
        return {"success": True, "data": audio_library.rename(client_id, req.id, req.name)}
    except audio_library.LibraryError as e:
        raise HTTPException(status_code=404 if e.code == "not_found" else 400, detail={"code": e.code})

class AudioLibraryFavouriteRequest(BaseModel):
    id: str
    favourite: bool = True

@app.post("/api/client/audio-library/favourite")
def client_audio_library_favourite(req: AudioLibraryFavouriteRequest, request: Request):
    client_id = _require_session(request)
    from core import audio_library
    try:
        return {"success": True, "data": audio_library.favourite(client_id, req.id, req.favourite)}
    except audio_library.LibraryError as e:
        raise HTTPException(status_code=404, detail={"code": e.code})

# Everything made for the client, each file with how it downloads in its original format (core/media_export):
# the page downloads them one after another; videos and big files come from Drive, never through us.
@app.get("/api/client/media-export")
def client_media_export(request: Request):
    client_id = _require_session(request)
    from core import media_export
    return {"success": True, "data": media_export.listing(client_id)}

@app.get("/api/client/media-inventory/thumb/{file_id}")
def client_media_inventory_thumb(file_id: str, request: Request):
    client_id = _require_session(request)
    from core import media_inventory
    try:
        content, content_type = media_inventory.thumbnail(client_id, file_id)
    except Exception as e:
        print(f"[media_inventory] thumbnail {file_id} for client {client_id} failed: {type(e).__name__}")
        raise HTTPException(status_code=404, detail={"code": "ERR_NO_THUMBNAIL"})
    # fetched server-side (service account) and cached; the browser keeps it a day
    return Response(content=content, media_type=content_type, headers={"Cache-Control": "private, max-age=86400"})

@app.post("/api/client/media-inventory/preview")
def client_media_inventory_preview(req: MediaInventorySelection, request: Request):
    # What a deletion will do (count, size, folders, affected posts) — nothing changes
    client_id = _require_session(request)
    from core import media_inventory
    return {"success": True, "data": media_inventory.preview(client_id, req.ids, req.filter, req.mode, req.exclude)}

@app.post("/api/client/media-inventory/delete")
def client_media_inventory_delete(req: MediaInventorySelection, request: Request):
    # Plain `def`: Drive calls. Used items are deleted too (the preview listed them).
    client_id = _require_session(request)
    from core import media_inventory
    try:
        return {"success": True, "data": media_inventory.delete(client_id, req.ids, req.filter, req.mode, by="client", exclude=req.exclude)}
    except ValueError as e:
        return {"success": False, "data": {"code": str(e)}}

class MediaInventorySettingsRequest(BaseModel):
    retention_enabled: bool = None
    retention_days: str = "keep"
    unused_days: str = "keep"

@app.get("/api/admin/media-inventory/{client_id}")
def admin_media_inventory(client_id: int, request: Request):
    # Control Room: the deletion log + the retention rule and preset day count
    _require_admin(request)
    from core import media_inventory
    return {"success": True, "data": {"settings": media_inventory.settings(client_id),
                                      "log": media_inventory.deletion_log(client_id)}}

@app.post("/api/admin/media-inventory/{client_id}/settings")
def admin_media_inventory_settings(client_id: int, req: MediaInventorySettingsRequest, request: Request):
    _require_admin(request)
    from core import media_inventory
    try:
        saved = media_inventory.save_settings(client_id, req.retention_enabled, req.retention_days, req.unused_days)
    except ValueError as e:
        return {"success": False, "data": {"code": str(e)}}
    return {"success": True, "data": {"settings": saved, "log": media_inventory.deletion_log(client_id)}}

# ─── Home: agent invitations + prerequisites + onboarding focus (core/home_focus) ─
def _home_lang(client_id: int, lang: str) -> str:
    from core import agent_actions, home_focus
    return lang if lang in home_focus.LANGS else agent_actions._lang(client_id)

@app.get("/api/client/team-work")
def client_team_work(request: Request, lang: str = "", days: int = 30, subject: str = ""):
    # "What the team did for you" (core/team_work): finished work of the five people the client knows, in plain
    # words. Never the admin timeline: no faults, approvals, vendors or money.
    client_id = _require_session(request)
    from core import team_work
    if subject and subject not in team_work.SUBJECTS:
        raise HTTPException(status_code=400, detail="unknown subject")
    return {"success": True, "data": team_work.build(client_id, lang=lang, days=days, subject=subject)}


@app.get("/api/client/home-focus")
def client_home_focus(request: Request, lang: str = ""):
    # The home page's agent invitation cards, the request to hand back once its
    # connections are there (resume), the first-tasks focus and the 3-month
    # goal track. Each part is read on its own: a failed one is left out.
    client_id = _require_session(request)
    from core import home_focus
    lang = _home_lang(client_id, lang)
    data = {"invites": home_focus.invites(client_id, lang)}
    # Staff viewing the client's dashboard must not consume the client's resume
    data["resume"] = {} if _admin_view_client(request) is not None else home_focus.resume(client_id)
    data["onboarding"] = home_focus.onboarding(client_id)
    try:
        from core import quarter_goals
        data["goals"] = quarter_goals.track(client_id, lang)
    except Exception as e:
        print(f"[home_focus] client {client_id}: goal track left out ({type(e).__name__})")
        data["goals"] = {}
    if _admin_view_client(request) is None:
        # The monthly report against the dated baseline: posted ONCE per month, by
        # the client's own visit (no scheduler job, no Cloud Run change). Staff viewing never posts it.
        try:
            from core import quarter_goals
            quarter_goals.post_monthly_if_due(client_id, lang)
        except Exception as e:
            print(f"[home_focus] client {client_id}: monthly report not posted ({type(e).__name__})")
    if _simulating_new(request):
        from core import client_journey, new_client_view
        try:
            data = new_client_view.home_focus(data, client_journey.connection_status(client_id))
        except Exception as e:
            print(f"[home_focus] client {client_id}: new-client view unavailable ({type(e).__name__})")
    return {"success": True, "data": data}

class InviteRequest(BaseModel):
    service: str
    lang: str = ""

@app.post("/api/client/invite")
def client_invite(req: InviteRequest, request: Request):
    # An invitation card's click: the opening line for that agent's chat, or —
    # when what the agent needs is not connected — the focus message first,
    # one connect item per gap, and the request kept to hand back afterwards.
    client_id = _require_session(request)
    from core import home_focus
    try:
        data = home_focus.start(client_id, req.service, _home_lang(client_id, req.lang))
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_SERVICE"})
    return {"success": True, "data": data}

# ─── Branding (core/branding): mockup attempts, brand kit, production quote ───
@app.get("/api/client/branding")
def client_branding(request: Request):
    # The dashboard's branding button: where the client stands (attempts used /
    # free ones left / approved) and the fixed terms line, in their language.
    # Also the branding STUDIO: every attempt (gallery), the kit, the per-item
    # help and the fixed lines (core/branding.gallery).
    client_id = _require_session(request)
    from core import agent_actions, branding
    lang = agent_actions._lang(client_id)
    data = branding.gallery(client_id, lang)
    if data.get("available"):
        data["view_url"] = branding.view_path(data["latest_attempt"]) if data.get("latest_attempt") else ""
    return {"success": True, "data": data}

@app.get("/api/client/branding/thumb/{attempt}")
def client_branding_thumb(attempt: int, request: Request):
    # One attempt's logo as an SVG IMAGE for the studio gallery (<img>: an
    # SVG shown that way never runs anything), under the mockups' sandbox CSP.
    client_id = _require_session(request)
    from fastapi.responses import Response
    from core import agent_actions, brand_mockups, branding
    try:
        svg = branding.logo_svg(client_id, attempt, agent_actions._lang(client_id))
    except Exception as e:
        print(f"[branding] client {client_id}: logo thumb unreadable ({type(e).__name__})")
        raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
    if not svg:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    return Response(svg, media_type="image/svg+xml", headers=brand_mockups.page_headers())

class BrandingCardRequest(BaseModel):
    kind: str            # approve | designer | upgrade | quote
    attempt: int = 0

# The studio's buttons never decide anything themselves: each one opens (or
# re-shows) THE card for that decision in ליאור's chat, and the client's click
# on the card is the decision — the same path as a card the agent proposed.
_BRAND_CARDS = {"approve": "approve_branding", "designer": "request_logo_designer",
                "upgrade": "upgrade_to_branding", "quote": "approve_production_quote"}

@app.post("/api/client/branding/card")
def client_branding_card(req: BrandingCardRequest, request: Request):
    client_id = _require_session(request)
    from core import agent_actions, branding
    name = _BRAND_CARDS.get(req.kind)
    if not name:
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_KIND"})
    lang = agent_actions._lang(client_id)
    params = {}
    if req.kind == "approve":
        params = {"attempt": int(req.attempt)}
    elif req.kind == "quote":
        try:
            current = branding.quote(client_id)
        except Exception:
            raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
        if current.get("status") != "sent":
            raise HTTPException(status_code=409, detail={"code": "no_open_quote"})
        params = {"quote": current.get("at")}
    out = agent_actions.propose(client_id, "client_chat", "media", {"name": name, "params": params},
                                context={"language": lang}, by_code=True)
    if not out.get("card"):
        # A plain refusal line (in their language) when the card itself refused
        line = out.get("refuse") or out.get("clarify") or ""
        raise HTTPException(status_code=409, detail={"code": out.get("error") or "refused", "message": line})
    return {"success": True, "data": {"card": out["card"], "notice": out.get("notice", "")}}

class BrandingRejectRequest(BaseModel):
    attempt: int

@app.post("/api/client/branding/reject")
def client_branding_reject(req: BrandingRejectRequest, request: Request, background_tasks: BackgroundTasks):
    # "Not this one" from the studio gallery: noted on the attempt (it uses no
    # attempt), and that attempt's open approval card is cancelled.
    client_id = _require_session(request)
    from core import agent_actions, branding
    try:
        result = branding.reject(client_id, req.attempt)
    except branding.BrandingError as e:
        raise HTTPException(status_code=409, detail={"code": e.code})
    for row in agent_actions._open_rows(client_id):
        if row.get("action") == "approve_branding" and int((row.get("params") or {}).get("attempt") or 0) == int(req.attempt):
            agent_actions.decide(row["id"], actor="client", actor_client_id=client_id, decision="cancel",
                                 background_tasks=background_tasks)
    return {"success": True, "data": result}

@app.get("/api/client/branding/view/{attempt}")
def client_branding_view(attempt: int, request: Request):
    # One attempt's mockup page: SVG drawn in code from the stored concept
    # (core/brand_mockups), under a sandbox CSP with no script source — it
    # cannot reach this origin's session.
    client_id = _require_session(request)
    from fastapi.responses import HTMLResponse
    from core import agent_actions, brand_mockups, branding
    try:
        page = branding.page(client_id, attempt, agent_actions._lang(client_id))
    except Exception as e:
        print(f"[branding] client {client_id}: mockup page unreadable ({type(e).__name__})")
        raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
    if not page:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    return HTMLResponse(page, headers=brand_mockups.page_headers())

# ─── The weekly content plan (core/content_team): one plan, one approval card ───
@app.get("/api/client/content-plan")
def client_content_plan(request: Request):
    client_id = _require_session(request)
    from core import content_team
    lang = request.query_params.get("lang") or "he"
    return {"success": True, "data": content_team.view(client_id, lang)}

# ─── The Social tab (core/social_queue): the ONE approval gate for social ─────
# Everything heading to a social channel waits here for the owner's final yes.
# Files stay in the client's Drive (the rows hold the Drive file id; preview and
# download use the existing media-drive routes). Admin "view as client" is
# read-only, like every other client write.

def _social_read_only(request: Request):
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})

def _social_error(e) -> HTTPException:
    return HTTPException(status_code=404 if e.code == "not_found" else 400, detail={"code": f"ERR_SOCIAL_{e.code.upper()}"})

@app.get("/api/client/social")
def client_social(request: Request, offset: int = 0, limit: int = 6, status: str = ""):
    client_id = _require_session(request)
    from core import social_queue
    lang = request.query_params.get("lang") or None
    status = status if status in social_queue.STATUSES else ""
    data = social_queue.view(client_id, lang, offset=offset, limit=limit, status=status)
    # The preview frames every post from THE formats table (sizes, ratios,
    # safe zones) — the page keeps no copy of those numbers
    from core import social_formats, social_preview
    data["formats"] = social_formats.table()
    data["profile"] = social_preview.profile(client_id)     # the client's actual account names, for the profile row
    return {"success": True, "data": data}

class SocialApproveRequest(BaseModel):
    ids: list

@app.post("/api/client/social/approve")
def client_social_approve(req: SocialApproveRequest, request: Request, background_tasks: BackgroundTasks):
    # The tab's approval card: one item, or several selected together. An
    # approved post COPY starts that post's production (core/post_pipeline)
    client_id = _require_session(request)
    _social_read_only(request)
    from core import post_pipeline, social_queue
    try:
        done = social_queue.approve(client_id, req.ids, by="client")
    except social_queue.QueueError as e:
        raise _social_error(e)
    # The SAME path every approval takes (the chat card, a typed yes): each
    # post's start line + running card come back, and the dashboard draws them
    # in the producer's chat AT ONCE — nobody has to tell the agent "אישרתי"
    productions = []
    started = post_pipeline.start(client_id, done, background_tasks, report=productions)
    productions += post_pipeline.already_running(client_id, [i for i in req.ids if i not in {d["id"] for d in done}])
    return {"success": True, "data": {"approved": [i["id"] for i in done], "production_started": started,
                                      "productions": productions,
                                      "waiting": social_queue.waiting_count(client_id)}}

@app.post("/api/client/social/delete")
def client_social_delete(req: SocialApproveRequest, request: Request):
    # Delete one item or several selected together: the queue item and its
    # approval state go; the media files stay in the Media tab. A published
    # item is only taken out of the queue view. Logged in the deletion log.
    client_id = _require_session(request)
    _social_read_only(request)
    from core import social_queue
    try:
        out = social_queue.delete(client_id, req.ids, by="client")
    except social_queue.QueueError as e:
        raise _social_error(e)
    return {"success": True, "data": {"deleted": [d["id"] for d in out["deleted"]], "published": out["published"],
                                      "waiting": social_queue.waiting_count(client_id)}}

class SocialCopyRequest(BaseModel):
    slides: list = None
    caption: str = None

@app.post("/api/client/social/{item_id}/copy")
def client_social_copy(item_id: str, req: SocialCopyRequest, request: Request):
    # The copy stage of a post: the owner edits a slide's headline / body or the
    # caption before approving — nothing has been generated yet
    client_id = _require_session(request)
    _social_read_only(request)
    from core import social_queue
    try:
        item = social_queue.edit_copy(client_id, item_id, slides=req.slides, caption=req.caption, by="client")
    except social_queue.QueueError as e:
        raise _social_error(e)
    return {"success": True, "data": {"id": item["id"], "status": item["status"]}}

class SocialCritiqueRequest(BaseModel):
    text: str

@app.post("/api/client/social/{item_id}/design")
def client_social_design_critique(item_id: str, req: SocialCritiqueRequest, request: Request,
                                  background_tasks: BackgroundTasks):
    # A text-slide design (core/slide_design): the manager's critique in their
    # own words → kept against the template → the agent revises the SPEC and
    # re-renders in the background. No credits at any point.
    client_id = _require_session(request)
    _social_read_only(request)
    from core import slide_design, social_queue
    try:
        item = slide_design.critique(client_id, item_id, req.text, by="client", background_tasks=background_tasks)
    except social_queue.QueueError as e:
        raise _social_error(e)
    except Exception as e:
        from core import slide_templates
        if isinstance(e, slide_templates.TemplateError):
            raise HTTPException(status_code=400, detail={"code": f"ERR_SOCIAL_{e.code.upper()}"})
        raise
    return {"success": True, "data": {"id": item.get("id", item_id), "state": (item.get("design") or {}).get("state")}}

@app.post("/api/client/social/{item_id}/design/without-character")
def client_social_design_without_character(item_id: str, request: Request):
    # A design that FAILED because a declared character was not drawn: the
    # client decides to go on without it. The declaration changes (recorded on
    # the item) and the card can be approved. Nothing is generated.
    client_id = _require_session(request)
    _social_read_only(request)
    from core import slide_design, social_queue
    try:
        item = slide_design.without_character(client_id, item_id, by="client")
    except social_queue.QueueError as e:
        raise _social_error(e)
    log_activity(client_id, "social_queue", "design_without_character", {"item_id": item_id}, {})
    return {"success": True, "data": {"id": item.get("id", item_id), "state": (item.get("design") or {}).get("state")}}

@app.get("/api/client/social/{item_id}/slide/{n}")
def client_social_slide_preview(item_id: str, n: int, request: Request):
    # One slide of a design under review, DRAWN now from its spec (milliseconds,
    # nothing stored). The card's <img>; read-only for admin view.
    client_id = _require_session(request)
    from core import slide_design, slide_renderer, slide_spec, social_queue
    try:
        png = slide_design.preview_png(client_id, item_id, n)
    except social_queue.QueueError as e:
        raise _social_error(e)
    except slide_renderer.RendererUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_RENDERER_UNAVAILABLE"})
    except (slide_renderer.RenderError, slide_spec.SpecInvalid, slide_spec.PaletteMissing):
        raise HTTPException(status_code=409, detail={"code": "ERR_SLIDE_RENDER"})
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})

class SocialEditRequest(BaseModel):
    caption: str = None
    channels: list = None
    planned_date: str = None

@app.post("/api/client/social/{item_id}/edit")
def client_social_edit(item_id: str, req: SocialEditRequest, request: Request):
    client_id = _require_session(request)
    _social_read_only(request)
    from core import social_queue
    try:
        item = social_queue.edit(client_id, item_id, caption=req.caption, channels=req.channels,
                                 planned_date=req.planned_date, by="client")
    except social_queue.QueueError as e:
        raise _social_error(e)
    return {"success": True, "data": {"id": item["id"], "status": item["status"]}}

class SocialRejectRequest(BaseModel):
    reason: str = ""
    asset_rejected: bool = False    # the owner marked the chosen picture as the problem
    asset_reason: str = ""          # one click or one line (core/asset_feedback)

@app.post("/api/client/social/{item_id}/reject")
def client_social_reject(item_id: str, req: SocialRejectRequest, request: Request):
    # Back to the producing agent: a line in their chat + the fix as a card
    client_id = _require_session(request)
    _social_read_only(request)
    from core import agent_actions, social_queue
    try:
        item = social_queue.reject(client_id, item_id, req.reason, by="client", lang=agent_actions._lang(client_id),
                                   asset_rejected=req.asset_rejected, asset_reason=req.asset_reason)
    except social_queue.QueueError as e:
        raise _social_error(e)
    return {"success": True, "data": {"id": item["id"], "producer": item.get("producer"),
                                      "fix_card": bool((item.get("sent_back") or {}).get("card"))}}

@app.post("/api/client/social/{item_id}/published")
def client_social_published(item_id: str, request: Request):
    # "I published it" — the one-tap channels, where the owner publishes himself
    client_id = _require_session(request)
    _social_read_only(request)
    from core import social_queue
    try:
        social_queue.mark_published(client_id, item_id, by="client")
    except social_queue.QueueError as e:
        raise _social_error(e)
    return {"success": True, "data": {"id": item_id}}

@app.get("/api/admin/control-room/{client_id}/social")
def admin_control_room_social(client_id: int, request: Request, offset: int = 0, limit: int = 20):
    # Read-only mirror of the client's Social tab
    _require_admin(request)
    from core import social_queue
    return {"success": True, "data": social_queue.view(client_id, "he", offset=offset, limit=limit)}

@app.get("/api/admin/social-queue")
def admin_social_queue(request: Request):
    # Every client's open queue in one place (Control Room list), read-only
    _require_admin(request)
    from core import social_queue
    rows = social_queue.all_pending()
    names = {}
    try:
        ids = [r["client_id"] for r in rows]
        if ids:
            names = {c["id"]: c.get("name") for c in (db.table("clients").select("id,name").in_("id", ids)
                                                         .execute().data or [])}
    except Exception:
        names = {}
    return {"success": True, "data": [{**r, "name": names.get(r["client_id"]) or f"#{r['client_id']}"} for r in rows]}


# ─── The organic SEO report (core/seo_report) — free, part of the organic service ───
@app.get("/api/client/seo-report")
def client_seo_report(request: Request):
    # The Performance tab's box: is organic in the package, is there a report, where to open it
    client_id = _require_session(request)
    from core import seo_report
    return {"success": True, "data": seo_report.status(client_id)}

def _stored_seo_report(client_id: int) -> dict:
    from core import seo_report
    try:
        value = seo_report.latest(client_id)
    except Exception as e:
        print(f"[seo_report] client {client_id}: stored report unreadable ({type(e).__name__})")
        raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
    if not value:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    return value

@app.get("/api/client/seo-report/view")
def client_seo_report_view(request: Request):
    # The stored report as one printable page (the browser's print makes the
    # PDF), under a sandbox CSP with no script source.
    client_id = _require_session(request)
    from core import seo_report
    return HTMLResponse(seo_report.page_html(_stored_seo_report(client_id)), headers=seo_report.page_headers())

# ─── The SEO audit (core/seo_audit): where the site stands, re-run on a schedule ───
@app.get("/api/client/seo-audit")
def client_seo_audit(request: Request):
    # The organic box: is there an audit, its one measured line, where to open it
    client_id = _require_session(request)
    from core import seo_audit
    return {"success": True, "data": seo_audit.status(client_id)}

@app.get("/api/client/seo-audit/view")
def client_seo_audit_view(request: Request):
    # The audit as the client reads it: one printable page under the same script-less sandbox CSP as the report.
    client_id = _require_session(request)
    from core import seo_audit, seo_report
    try:
        view = seo_audit.client_view(client_id)
    except Exception as e:
        print(f"[seo_audit] client {client_id}: stored audit unreadable ({type(e).__name__})")
        raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
    if not view.get("has_audit"):
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    designed = _designed_organic_page(client_id)
    if designed:
        return designed
    return HTMLResponse(seo_audit.page_html(view), headers=seo_report.page_headers())

def _designed_organic_page(client_id: int):
    # The report in the approved design INSTEAD of the old page: only for a client the owner opened it for (admin
    # setting organic_report_design_client_ids, default 27) or once he switched it on for everyone
    # (organic_report_design_enabled, default off). Anything missing or failing = None = the old page stays.
    try:
        from core import client_language, organic_report_page as _page
        if not _page.organic_report.design_open_for(client_id):
            return None
        report = _page.organic_report.view(client_id)
        if not report.get("available"):
            return None
        return HTMLResponse(_page.page_html(report, client_language.resolve(client_id)), headers=_page.page_headers())
    except Exception as e:
        print(f"[organic_page] client {client_id}: designed page not served ({type(e).__name__})")
        return None

@app.get("/api/seo-audit/run-due", dependencies=_admin_only)
def seo_audit_run_due():
    # Cloud Scheduler job seo-audit-rerun (X-Admin-Key): SENDS the re-run of ONE audit older than a month, for a
    # client that already has one. Never starts a first audit. The results are collected by seo-audit-collect.
    from core import seo_audit
    return {"success": True, "data": seo_audit.run_due()}

@app.get("/api/seo-audit/collect-due", dependencies=_admin_only)
def seo_audit_collect_due():
    # Cloud Scheduler job seo-audit-collect (X-Admin-Key), every 5 minutes: one free look at every audit in flight;
    # finishes at most ONE per call (pages, links, strategy). Plain `def`: the finishing stage lives in this request.
    from core import seo_audit
    return {"success": True, "data": seo_audit.collect_due()}

@app.post("/api/admin/seo-audit/run/{client_id}", dependencies=_admin_only)
def admin_seo_audit_run(client_id: int):
    # The owner SENDS one client's audit. Its only input is the client id. Spends from the paid data balance,
    # behind the daily ceiling. Answers the reason by name when it cannot be sent. The audit is collected later.
    from core import seo_audit
    try:
        seo_audit.start(client_id)
    except seo_audit.AuditError as e:
        raise HTTPException(status_code=409, detail={"code": e.code, "detail": e.detail})
    return _seo_audit_look(client_id)

@app.post("/api/admin/seo-audit/collect/{client_id}", dependencies=_admin_only)
def admin_seo_audit_collect(client_id: int):
    # One look at this client's audit in flight (not charged); finishes it when everything is in or the bound passed.
    return _seo_audit_look(client_id)

def _seo_audit_look(client_id: int) -> dict:
    from core import seo_audit
    got = seo_audit.collect(client_id)
    data = {"state": got["state"], "run": got.get("run")}
    if got["state"] == "complete":
        data.update(built_at=got["audit"]["built_at"], view=seo_audit.client_view(client_id))
    return {"success": True, "data": data}

@app.get("/api/admin/seo-audit/status/{client_id}", dependencies=_admin_only)
def admin_seo_audit_status(client_id: int):
    # READ ONLY (scripts/seo_audit_status.sh): in flight or closed, what was collected, what it cost. It reads what is
    # stored and nothing else: no call to the data source, nothing sent, nothing charged, nothing finished.
    from core import seo_audit
    return {"success": True, "data": seo_audit.flight_status(client_id)}

@app.get("/api/admin/request-timing", dependencies=_admin_only)
def admin_request_timing(prefix: str = "/api/"):
    # READ ONLY (scripts/page_speed_report.sh): the server time of every data request, per client page - median and
    # worst on a warm instance, and separately the requests that arrived after the instance was idle. This instance only.
    from core import request_timing
    return {"success": True, "data": request_timing.report(prefix if prefix.startswith("/api/") else "/api/")}

@app.post("/api/admin/request-timing/reset", dependencies=_admin_only)
def admin_request_timing_reset():
    # Empties the timing table of this instance (before a measured run). Touches nothing else.
    from core import request_timing
    request_timing.reset()
    return {"success": True}

class SerpCompareRequest(BaseModel):
    phrases: list = []
    domain: str = ""
    confirm: str = ""         # the typed word SPEND

@app.get("/api/admin/serp-compare/{client_id}", dependencies=_admin_only)
def admin_serp_compare(client_id: int):
    # The owner's controlled comparison (core/serp_compare, scripts/serp_compare.sh): what is stored. Reads only.
    from core import serp_compare
    return {"success": True, "data": serp_compare.view(client_id), "listed_cost_usd": serp_compare.listed_cost(serp_compare.MAX_PHRASES)}

@app.post("/api/admin/serp-compare/{client_id}/collect", dependencies=_admin_only)
def admin_serp_compare_collect(client_id: int, again: bool = False, reparse: bool = False):
    # one look at the queued reads (not charged). again=true fetches every queued answer anew by its task id (still
    # not charged); reparse=true reads the stored whole answers again and calls nobody.
    from core import serp_compare
    if reparse:
        return {"success": True, "data": serp_compare.reparse(client_id)}
    return {"success": True, "data": serp_compare.collect(client_id, again=again)}

@app.post("/api/admin/serp-compare/{client_id}/live", dependencies=_admin_only)
def admin_serp_compare_live(client_id: int, req: SerpCompareRequest):
    # REAL MONEY: ONLY the live reads of the stored phrases, sent again. The typed word SPEND.
    from core import serp_compare
    if req.confirm != "SPEND":
        raise HTTPException(status_code=400, detail="a live read spends real money: send confirm=SPEND")
    # Answers at once: the reads are background work (the /work route below), the script polls the stored run.
    try:
        return {"success": True, "data": serp_compare.live_again(client_id)}
    except serp_compare.InFlight as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/admin/round2/first-read/{client_id}", dependencies=_admin_only)
def admin_round2_first_read(client_id: int):
    # The owner's read-out of one client's Search Console and Analytics connections (core/round2_first_read): reads
    # only, through the client's own grants, each failed call with Google's own answer. Plain `def`: blocking calls.
    from core import round2_first_read
    return {"success": True, "data": round2_first_read.report(client_id)}

@app.post("/api/admin/serp-compare/{client_id}/work", dependencies=_admin_only)
def admin_serp_compare_work(client_id: int, run: str = ""):
    # THE READS of a comparison the owner opened with the typed word (start / live), in a request of their own: the
    # service calls this itself. It runs only the run whose id is stored as queued, once. Plain `def`: blocking calls.
    from core import serp_compare
    return {"success": True, "data": serp_compare.work(client_id, run)}

@app.post("/api/admin/serp-compare/{client_id}/start", dependencies=_admin_only)
def admin_serp_compare_start(client_id: int, req: SerpCompareRequest):
    # REAL MONEY (a few cents at most; the ceiling is in core/serp_compare): only with the typed word SPEND.
    # No audit: no stored audit is touched and no client is told. ANSWERS AT ONCE with the run id: the reads are
    # background work (the /work route above); a run still working refuses a second one (409).
    from core import serp_compare
    if req.confirm != "SPEND":
        raise HTTPException(status_code=400, detail="the comparison spends real money: send confirm=SPEND")
    try:
        return {"success": True, "data": serp_compare.start(client_id, req.phrases, domain=req.domain)}
    except serp_compare.InFlight as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/admin/seo-audit/hold/{client_id}", dependencies=_admin_only)
def admin_seo_audit_hold(client_id: int, release: bool = False, note: str = ""):
    # The owner holds one client's stored audit ("held, measurement unreliable": the client is not shown it, no agent
    # quotes it) or lifts a hold he set. Nothing is deleted. scripts/seo_audit_hold.sh
    from core import seo_audit
    return {"success": True, "data": seo_audit.hold(client_id, note=note, release=release)}

class CharacterizationResetRequest(BaseModel):
    confirm: str = ""
    include_goals: bool = False
    cold_start: bool = False

@app.get("/api/admin/characterization-reset/{client_id}", dependencies=_admin_only)
def admin_characterization_reset_plan(client_id: int):
    # READS ONLY: what a reset of the deep characterization would clear (core/intake_reset.plan).
    # scripts/characterization_reset.sh
    from core import intake_reset
    return {"success": True, "data": intake_reset.plan(client_id)}

@app.post("/api/admin/characterization-reset/{client_id}", dependencies=_admin_only)
def admin_characterization_reset_run(client_id: int, req: CharacterizationResetRequest):
    # The deep characterization ONLY: its answers and its conversation state. Never a connection, a key, a chosen
    # property or the brief (core/intake_reset, mode "characterization"; compared before and after).
    from core import intake_reset
    try:
        return {"success": True, "data": intake_reset.run(client_id, req.confirm, by="owner_script", mode="characterization",
                                                          include_goals=req.include_goals, cold_start=req.cold_start)}
    except intake_reset.ResetError as e:
        raise HTTPException(status_code=400, detail={"code": e.code, "message": e.detail})

@app.get("/api/admin/seo-audit/raw/{client_id}", dependencies=_admin_only)
def admin_seo_audit_raw(client_id: int):
    # READ ONLY (scripts/seo_audit_raw.sh ID): what the stored audit holds per phrase, every host of the client found
    # in it, and the request parameters of the queued read beside the live probe's. No vendor call.
    from core import seo_audit
    return {"success": True, "data": seo_audit.raw_view(client_id)}

@app.get("/api/admin/seo-research/{client_id}", dependencies=_admin_only)
def admin_seo_research(client_id: int):
    # READ ONLY (scripts/seo_research.sh ID): the stored research for the owner's approval - the business picture, the
    # audience hypotheses with their evidence, the topics, the phrase list in three groups, the reviewer's word.
    from core import seo_method
    return {"success": True, "data": seo_method.owner_view(client_id)}

@app.post("/api/admin/seo-research/{client_id}/run", dependencies=_admin_only)
def admin_seo_research_run(client_id: int):
    # The method run for one client (docs/SEO-METHOD.md): the stored audit + Keyword Planner + the thinking calls.
    # NO paid search read, nothing told to the client, nothing changed on a site. Plain `def`: minutes of blocking work.
    # ANSWERS AT ONCE with the run's id (2026-12-05: the run outlived the caller's connection); the work happens in a
    # request of its own (`/work`), stored stage by stage. A second run while one is in flight is refused.
    from core import seo_method
    opened = seo_method.run(client_id, _home_lang(client_id, ""))
    return {"success": opened["started"], "data": opened}

@app.post("/api/admin/seo-research/{client_id}/work", dependencies=_admin_only)
def admin_seo_research_work(client_id: int, run: str = ""):
    # The run itself, called by the service (seo_method._hand_over). Plain `def`: minutes of blocking work.
    from core import seo_method
    return {"success": True, "data": seo_method.work(client_id, run)}

@app.get("/api/admin/seo-research/{client_id}/status", dependencies=_admin_only)
def admin_seo_research_status(client_id: int, cost: bool = False):
    # FREE, stored rows only: where the run stands. With cost: what each metered run of the method cost (client_costs).
    from core import seo_method
    data = seo_method.run_status(client_id)
    if cost:
        from core import cost_tracker
        costs = cost_tracker.action_costs("seo_research")
        costs["latest"] = [r for r in costs.get("latest") or [] if r.get("client_id") == client_id]
        data["cost"] = costs
    return {"success": True, "data": data}

@app.get("/api/admin/seo-research/{client_id}/dropped", dependencies=_admin_only)
def admin_seo_research_dropped(client_id: int, ask: bool = False):
    # READ ONLY: what Keyword Planner did with every candidate of the stored run that is in no topic. With ask it asks
    # Keyword Planner now for exactly those phrases (no money; counts in the client's daily planner calls).
    from core import seo_method
    return {"success": True, "data": seo_method.dropped_report(client_id, ask)}

@app.get("/api/admin/seo-newsite/{client_id}", dependencies=_admin_only)
def admin_seo_newsite(client_id: int, as_new: bool = False):
    # READ ONLY (scripts/seo_research.sh ID as_new): the stored "no site" track of the method (core/seo_newsite) - the
    # state and its evidence, the presence inventory, the field picture, the page map, the goals, the reviewer's word.
    # as_new = the owner's dry run, stored apart from the real track.
    from core import seo_newsite
    return {"success": True, "data": seo_newsite.owner_view(client_id, as_new)}

@app.post("/api/admin/seo-newsite/{client_id}/run", dependencies=_admin_only)
def admin_seo_newsite_run(client_id: int, as_new: bool = False, crawl_pages: int = 0, paid: bool = True):
    # One run of the track for one client. It classifies the client first (A/B/C/D/unknown); only A and D go through
    # the track. as_new: the owner's DRY RUN - the client is treated as having no site, the result is stored apart,
    # nothing is recorded anywhere else and nothing is said to the client. Paid reads go through the paid connector's
    # own switch and ceilings (WHEN IT IS ON, THIS RUN SPENDS MONEY: up to 13 results pages, 2 link-count requests and
    # 3 crawls). paid=false buys none of them. Answers at once with the run's id.
    from core import seo_newsite
    opened = seo_newsite.run(client_id, _home_lang(client_id, ""), as_new, crawl_pages or None, paid)
    return {"success": opened["started"], "data": opened}

@app.post("/api/admin/seo-newsite/{client_id}/work", dependencies=_admin_only)
def admin_seo_newsite_work(client_id: int, run: str = "", as_new: bool = False):
    # The run itself, called by the service (seo_newsite._hand_over). Plain `def`: minutes of blocking work.
    from core import seo_newsite
    return {"success": True, "data": seo_newsite.work(client_id, run, as_new)}

@app.get("/api/admin/seo-newsite/{client_id}/status", dependencies=_admin_only)
def admin_seo_newsite_status(client_id: int, as_new: bool = False):
    # FREE, the stored row only: where the run stands.
    from core import seo_newsite
    return {"success": True, "data": seo_newsite.run_status(client_id, as_new)}

@app.get("/api/admin/seo-cycle/{client_id}", dependencies=_admin_only)
def admin_seo_cycle(client_id: int):
    # READ ONLY: the client's three-month periods (core/seo_cycle) - each baseline, its goals, its review.
    from core import seo_cycle
    return {"success": True, "data": seo_cycle.owner_view(client_id)}

@app.post("/api/admin/seo-cycle/{client_id}/review", dependencies=_admin_only)
def admin_seo_cycle_review(client_id: int):
    # Build the review of the client's open period NOW from what is stored (no paid read, one reviewer call). Stored
    # for the owner; nothing is released or announced to the client by this.
    from core import seo_cycle
    got = seo_cycle.review_now(client_id)
    return {"success": bool(got.get("built")), "data": got}

@app.get("/api/seo-cycle/run-due", dependencies=_admin_only)
def seo_cycle_run_due():
    # Cloud Scheduler job seo-cycle-review (X-Admin-Key), nightly: THE END-OF-PERIOD TICK (core/seo_cycle.run_due).
    # One client a night; no paid read is bought; the finished review is stored for the owner only.
    from core import seo_cycle
    return {"success": True, "data": seo_cycle.run_due()}

@app.get("/api/admin/article-cost", dependencies=_admin_only)
def admin_article_cost():
    # READ ONLY (scripts/article_cost.sh): what one site article really cost to produce, from the metered rows of
    # the article path (draft, and each revision). No article is written by this call.
    from core import cost_tracker
    draft = cost_tracker.action_costs("article_draft")
    revision = cost_tracker.action_costs("article_revision")
    return {"success": True, "data": {
        "draft": draft, "revision": revision,
        "what_a_draft_is": "live site grounding, one web-search intent call, brief, draft, critique, revise - text only; "
                           "no image is generated on this path (image SUGGESTIONS are text)",
        "not_included": "the paid SEO-data spend of the audit, the shared SEO tool, staff time"}}

@app.get("/api/admin/seo-audit/{client_id}", dependencies=_admin_only)
def admin_seo_audit(client_id: int, html: int = 0):
    # What is stored for one client: the raw audit (every figure with its state) + the client's view; html=1 = the
    # page. An audit in flight is shown to the owner as `in_flight` and is never part of the client's view.
    from core import seo_audit, seo_report
    value = seo_audit.stored(client_id)
    pending = seo_audit._pending(client_id)
    flight = seo_audit.pending_facts(pending) if pending else None
    if not value:
        if flight:
            return {"success": True, "data": {"state": "waiting", "run": flight}}
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND", "why": seo_audit.refusal(client_id)})
    view = seo_audit.client_view(client_id, value=value)
    if html:
        return HTMLResponse(seo_audit.page_html(view), headers=seo_report.page_headers())
    return {"success": True, "data": {"state": "complete", "stored": value, "run": seo_audit.run_facts(value["latest"]),
                                      "in_flight": flight, "view": view}}

@app.get("/api/admin/organic-report/{client_id}", dependencies=_admin_only)
def admin_organic_report(client_id: int):
    # OWNER PREVIEW of the organic report in the approved design (core/organic_report), built NEXT TO the existing
    # report: the page's data + what is hidden and why + the tasks the system cannot execute. Stored rows only: no
    # vendor call, no model call, no write. No client route reads this module until the owner says so.
    from core import organic_report_page as _page
    return {"success": True, "data": _page.organic_report.view(client_id)}

def _organic_preview(client_id: int, lang: str, held: int, forecast: int):
    # THE DESIGNED PAGE for the owner. held=1 draws an audit that is HELD (a client never sees one); forecast=1 draws
    # the forecast even when it is off for the client. Both are said in the strip at the top of the page.
    from core import organic_report_page as _page
    report = _page.organic_report.view(client_id, include_held=bool(held), show_forecast=True if forecast else None)
    if not report.get("available"):
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND", "why": report.get("reason")})
    shown = report["owner"]["forecast_shown_to_client"]
    banner = ("OWNER PREVIEW - not what the client sees today." + (" The audit behind it may be HELD (held=1)." if held else "")
              + (" Forecast: ON for this client." if shown and not forecast else " Forecast: shown here only, OFF for the client." if forecast else " Forecast: hidden (off for this client)."))
    return HTMLResponse(_page.page_html(report, lang, banner=banner), headers=_page.page_headers())

@app.get("/api/admin/organic-report/{client_id}/page", dependencies=_admin_only)
def admin_organic_report_page(client_id: int, lang: str = "he", held: int = 0, forecast: int = 0):
    return _organic_preview(client_id, lang, held, forecast)

@app.get("/api/admin/organic-report/{client_id}/preview")
def admin_organic_report_browser(client_id: int, request: Request, lang: str = "he", held: int = 0, forecast: int = 0):
    # the same page for the owner's BROWSER (the admin session of /admin), so it can be seen as a client would see it
    _require_admin(request)
    return _organic_preview(client_id, lang, held, forecast)

@app.get("/api/client/seo-report/export")
def client_seo_report_export(request: Request, format: str = "docx"):
    # The same stored report as a file: Word, Excel or CSV (core/export_service). No model, no Google API.
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    if format not in ("docx", "xlsx", "csv"):
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_FORMAT"})
    from core import export_service, seo_report
    table = seo_report.export_table(_stored_seo_report(client_id))
    if format == "docx":
        body = export_service.to_docx(table["title"], table["subtitle"], table["columns"], table["rows"],
                                      summary=table["summary"], rtl=table["rtl"])
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif format == "xlsx":
        body = export_service.to_xlsx(table["title"], table["columns"], table["rows"])
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        body = export_service.to_csv(table["columns"], table["rows"])
        media = "text/csv; charset=utf-8"
    return Response(content=body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="seo-report.{format}"',
                             "Cache-Control": "no-store"})

class BrandingQuoteRequest(BaseModel):
    costs: dict            # {item: OUR cost in ILS}; items from branding.QUOTE_ITEMS
    note: str = ""

class BrandingGrantRequest(BaseModel):
    attempts: int = 1

@app.get("/api/admin/branding/{client_id}")
def admin_branding(client_id: int, request: Request):
    _require_admin(request)
    from core import branding
    value = branding.state(client_id)
    return {"success": True, "data": {
        "summary": branding.summary(client_id), "kit": branding.kit(client_id), "quote": value.get("quote") or {},
        "extra_attempt_price_ils": branding.extra_attempt_price_ils(value),
        "attempts": [{"n": a.get("n"), "at": a.get("at"), "direction": a.get("direction"),
                      "cost_ils": a.get("cost_ils"), "model": a.get("model")} for a in value.get("attempts") or []]}}

@app.post("/api/admin/branding/{client_id}/quote")
def admin_branding_quote(client_id: int, req: BrandingQuoteRequest, request: Request):
    # Staff enter what each item costs US; the client's price is cost × 2
    # (core/branding.QUOTE_MULTIPLIER) and reaches them as ONE approval card.
    _require_admin(request)
    from core import branding, branding_actions
    try:
        result = branding_actions.send_quote(client_id, req.costs or {}, req.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_QUOTE", "message": str(e)})
    except branding.BrandingError as e:
        raise HTTPException(status_code=409, detail={"code": e.code})
    return {"success": not result.get("error"), "data": {"quote": result["quote"], "card_sent": bool(result.get("card"))}}

@app.post("/api/admin/branding/{client_id}/grant")
def admin_branding_grant(client_id: int, req: BrandingGrantRequest, request: Request):
    # More free attempts for one client (the manual answer while the
    # extra-attempt charge is switched off)
    _require_admin(request)
    from core import branding
    return {"success": True, "data": branding.grant_attempts(client_id, req.attempts)}

@app.get("/api/admin/control-room/{client_id}/media-drive")
def admin_media_drive(client_id: int, request: Request, folder: str = "", page_token: str = "",
                      page: int = 0, refresh: bool = False):
    _require_admin(request)
    return _drive_mirror_response(client_id, folder, page_token, page, refresh)

@app.get("/api/admin/control-room/{client_id}/media-drive/thumb/{file_id}")
def admin_media_drive_thumb(client_id: int, file_id: str, request: Request):
    _require_admin(request)
    return _drive_thumb_response(client_id, file_id)

@app.get("/api/client/media-assets")
def client_media_assets(request: Request, kind: str = ""):
    """EVERYTHING ever created for this client - not just the pending-approval
    queue the homepage shows. Approval state is a moment in an asset's life;
    this is the whole library."""
    client_id = _require_session(request)
    assets = _client_media_assets(client_id)
    if kind:
        assets = [a for a in assets if a["kind"] == kind]
    counts = {}
    for asset in assets:
        counts[asset["kind"]] = counts.get(asset["kind"], 0) + 1
    # The browsable Drive folder link is best-effort: media may not be
    # configured, and that must not empty out an otherwise valid asset list.
    # folder_status says WHY there is no link, so the Media tab can explain
    # instead of showing a silently greyed-out button.
    try:
        from agents.media_agent import media_folder_status
        # media_folder_status creates + shares the folder on first ask — a
        # write the admin view must not trigger (core/admin_view)
        folder = ({"status": "admin_view"} if _admin_view_client(request) is not None
                  else media_folder_status(client_id))
    except Exception as e:
        print(f"[media_assets] folder status unavailable for client {client_id}: {e}")
        folder = {"status": "error", "reason": "other"}
    return {"success": True, "data": {"assets": assets, "counts": counts,
                                      "folder_link": folder.get("link", ""),
                                      "folder_status": folder["status"]}}

# ─── File exports (PDF / Excel / Google Doc) ─────────────────────────────────

def _export_dataset(client_id: int, dataset: str) -> dict:
    """One dict per exportable view: {title, subtitle, columns, rows}. Adding a
    dataset is a new branch here and nothing else - the three renderers in
    core/export_service all consume this same shape."""
    client = get_client(client_id) or {}
    name = client.get("name") or f"client-{client_id}"

    if dataset == "leads":
        rows = client_leads_service.list_leads(client_id, limit=1000)
        status_he = {"new": "חדש", "contacted": "נוצר קשר", "qualified": "מתאים",
                     "won": "נסגר", "lost": "לא רלוונטי"}
        return {
            "title": "הלידים שלי",
            "subtitle": name,
            "columns": [("created_at", "תאריך"), ("name", "שם"), ("phone", "טלפון"),
                        ("email", "אימייל"), ("message", "הודעה"),
                        ("source", "מקור"), ("status", "סטטוס"), ("notes", "הערות")],
            "rows": [{**r, "status": status_he.get(r.get("status"), r.get("status", ""))}
                     for r in rows],
        }

    if dataset == "media":
        kind_he = {"image": "תמונה", "video": "סרטון", "avatar": "וידאו אווטאר",
                   "script": "תסריט צילום", "document": "מסמך"}
        return {
            "title": "המדיה שנוצרה עבורי",
            "subtitle": name,
            "columns": [("created_at", "תאריך"), ("kind", "סוג"),
                        ("platform", "פלטפורמה"), ("title", "תיאור"), ("link", "קישור")],
            "rows": [{**a, "kind": kind_he.get(a["kind"], a["kind"])}
                     for a in _client_media_assets(client_id)],
        }

    if dataset == "activity":
        return {
            "title": "פעילות המערכת",
            "subtitle": name,
            "columns": [("created_at", "תאריך"), ("agent_name", "סוכן"),
                        ("action_type", "פעולה")],
            "rows": get_activity(client_id, limit=500),
        }

    if dataset == "billing":
        sub = _client_subscription_info(client_id)
        transactions = []
        if sub["subscription_id"]:
            try:
                start = sub["checkout_at"] or (
                    datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
                transactions = list_subscription_transactions(
                    sub["subscription_id"], start, datetime.now(timezone.utc).isoformat())
            except Exception as e:
                print(f"[export] billing transactions failed for client {client_id}: {e}")
        # list_subscription_transactions already flattens PayPal's nested
        # amount_with_breakdown into {date, amount, currency, status} - the
        # same rows the billing card renders. Don't re-derive them here.
        return {
            "title": "היסטוריית חיובים",
            "subtitle": name,
            "columns": [("date", "תאריך"), ("amount", "סכום"),
                        ("currency", "מטבע"), ("status", "סטטוס")],
            "rows": transactions,
        }

    raise HTTPException(status_code=404, detail={"code": "ERR_UNKNOWN_DATASET"})

@app.get("/api/client/export/{dataset}")
def client_export(dataset: str, request: Request, format: str = "xlsx"):
    """format=xlsx  -> a real .xlsx download (written by core/export_service,
                       stdlib zipfile - no new dependency).
       format=pdf   -> a print-styled HTML page that opens its own print
                       dialog; the client saves it as PDF from there. See
                       core/export_service's docstring for why the PDF is not
                       rendered server-side (Hebrew needs an embedded font +
                       bidi shaping that the container does not have)."""
    # Plain `def`: the billing dataset makes blocking PayPal calls
    client_id = _require_session(request)
    data = _export_dataset(client_id, dataset)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if format == "pdf":
        return Response(
            content=export_service.print_html(
                data["title"], data["subtitle"], data["columns"], data["rows"]),
            media_type="text/html; charset=utf-8",
        )
    if format == "xlsx":
        return Response(
            content=export_service.to_xlsx(data["title"], data["columns"], data["rows"]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition":
                     f'attachment; filename="uallak-{dataset}-{stamp}.xlsx"'},
        )
    raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_FORMAT"})

def _export_doc_to_drive(client_id: int, client: dict, title: str, html: str) -> dict:
    """A native Google Doc in the client's exports folder, wherever their
    files live (core/drive_storage). In OUR Shared Drive it is shared with
    the client as a writer (their OWN data — edit rights to copy it
    comfortably); in their own Drive it is already theirs."""
    from agents.media_agent import _subfolder
    from core import drive_storage
    with drive_storage.scope(client_id):
        uploaded = drive_service.upload_google_doc(_subfolder(client_id, "exports"), title, html)
        if client.get("email") and drive_storage.location(client_id)["kind"] != drive_storage.CLIENT:
            drive_service.share_with_user(uploaded["id"], client["email"], role="writer")
    return uploaded

@app.post("/api/client/export/{dataset}/google-doc")
def client_export_google_doc(dataset: str, request: Request):
    """Creates a REAL, editable Google Doc of the dataset and returns its link.

    OWNERSHIP CAVEAT, stated plainly because it is a real limitation: the Doc
    is created by OUR service account, in uallak's Drive, and then shared with
    the client's email as a writer. It is not created IN the client's own
    Drive, because no client-side Google OAuth in this codebase carries a
    Drive scope - the client Google flows (Ads, GTM, YouTube) request
    advertising scopes only. The client can 'Make a copy' to own it
    outright. Round 2 (DRIVE_FILE_ENABLED, off) closes that gap: once the
    client's files live in their OWN Drive (core/drive_storage), the Doc is
    created there, owned by them, and nothing is shared."""
    # Plain `def`: Drive HTTP calls
    client_id = _require_session(request)
    from core import drive_storage
    # Media gate only - the offboarding ARCHIVE folder has nothing to do with this
    if not drive_storage.configured(client_id):
        raise HTTPException(status_code=503, detail={"code": "ERR_MEDIA_NOT_CONFIGURED"})

    data = _export_dataset(client_id, dataset)
    client = get_client(client_id) or {}
    try:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S")
        uploaded = _export_doc_to_drive(client_id, client, f"{data['title']} — {stamp}",
                                        export_service.doc_html(data["title"], data["subtitle"],
                                                                data["columns"], data["rows"]))
    except Exception as e:
        print(f"[export] google doc failed for client {client_id}/{dataset}: {e}")
        raise HTTPException(status_code=502, detail={"code": "ERR_GOOGLE_DOC_FAILED"})

    log_activity(client_id, "export_service", "export_google_doc_created",
                 {"dataset": dataset}, {"link": uploaded.get("webViewLink", "")})
    return {"success": True, "data": {"link": uploaded.get("webViewLink", ""),
                                      "shared_with": client.get("email", "")}}

# ─── Ownership & portability (core/ownership) ────────────────────────────────
# Everything the business owns, our access to it, and leaving: the
# "החשבונות והנכסים שלי" page, "ייצוא הכל", the handover document and the
# admin offboarding kit. No route here ever reads a secret.

@app.get("/api/client/ownership")
def client_ownership(request: Request, lang: str = "he"):
    # Plain `def`: blocking Supabase reads
    client_id = _require_session(request)
    from core import ownership
    accounts = get_accounts(client_id)
    return {"success": True, "data": {
        "accounts": ownership.accounts_view(client_id, _DISCONNECT_GROUPS, lang, accounts=accounts),
        "assets": ownership.assets_view(client_id, lang, accounts=accounts),
    }}

def _handover_file(doc: dict, fmt: str, client_id: int) -> Response:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if fmt == "pdf":
        return Response(content=export_service.print_html(doc["title"], doc["subtitle"], doc["columns"],
                                                          doc["rows"], summary=doc["summary"]),
                        media_type="text/html; charset=utf-8")
    if fmt == "docx":
        return Response(content=export_service.to_docx(doc["title"], doc["subtitle"], doc["columns"],
                                                       doc["rows"], summary=doc["summary"]),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition":
                                 f'attachment; filename="uallak-handover-{client_id}-{stamp}.docx"'})
    raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_FORMAT"})

@app.get("/api/client/ownership/handover")
def client_ownership_handover(request: Request, format: str = "pdf"):
    """The handover document for THIS session's client, any time — not only
    when leaving: knowing what you own is the point."""
    client_id = _require_session(request)
    from core import ownership
    doc = ownership.handover(client_id, _DISCONNECT_GROUPS, get_client(client_id) or {})
    return _handover_file(doc, format, client_id)

def _export_all_zip(client_id: int) -> bytes:
    """"ייצוא הכל": one .zip of files in the formats we already export —
    Excel per dataset, the full record as JSON, the handover document — built
    for the SESSION's client only. A part that fails is listed in the README
    instead of sinking the rest. Videos and media are LINKS (they never pass
    through our server — core/drive_download)."""
    import io
    import zipfile
    from core import landing_pages, outreach_tracker, ownership
    files, missing = {}, []

    def add(name: str, build):
        try:
            content = build()
        except Exception as e:
            print(f"[export_all] client {client_id}: {name} failed: {type(e).__name__}")
            missing.append(name)
            return
        if content is not None:
            files[name] = content

    def dataset(name: str):
        data = _export_dataset(client_id, name)
        return export_service.to_xlsx(data["title"], data["columns"], data["rows"])

    def outreach():
        rows = outreach_tracker.page(client_id)["rows"]
        if not rows:
            return None
        columns, table = outreach_tracker.export_table(rows)
        return export_service.to_xlsx("פניות לעסקים", columns, table)

    def landing():
        pages = landing_pages.list_pages(client_id)
        if not pages:
            return None
        rows = []
        for p in pages:
            content = p.get("content") or {}
            rows.append({"created_at": p.get("created_at"), "title": p.get("title"), "slug": p.get("slug"),
                         "status": p.get("status"), "headline": content.get("headline"),
                         "subheadline": content.get("subheadline"),
                         "benefits": " • ".join(content.get("benefits") or []),
                         "sections": " • ".join(f"{s.get('title', '')}: {s.get('body', '')}"
                                                for s in content.get("sections") or []),
                         "cta_text": content.get("cta_text")})
        return export_service.to_xlsx("דפי נחיתה", [
            ("created_at", "תאריך"), ("title", "שם"), ("slug", "כתובת"), ("status", "סטטוס"),
            ("headline", "כותרת"), ("subheadline", "כותרת משנה"), ("benefits", "יתרונות"),
            ("sections", "חלקים"), ("cta_text", "כפתור")], rows)

    def handover():
        doc = ownership.handover(client_id, _DISCONNECT_GROUPS, get_client(client_id) or {})
        return export_service.to_docx(doc["title"], doc["subtitle"], doc["columns"], doc["rows"],
                                      summary=doc["summary"])

    add("leads.xlsx", lambda: dataset("leads"))
    add("media-and-videos.xlsx", lambda: dataset("media"))
    add("outreach.xlsx", outreach)
    add("landing-pages.xlsx", landing)
    add("activity-report.xlsx", lambda: dataset("activity"))
    add("billing.xlsx", lambda: dataset("billing"))
    add("handover.docx", handover)
    add("full-record.json", lambda: json.dumps(_build_client_export(client_id), ensure_ascii=False,
                                                indent=2, default=str).encode("utf-8"))

    readme = ["ייצוא הכל — uallak",
              "כל הקבצים כאן שייכים לעסק שלך. אין בהם אף מפתח או סיסמה.",
              "תמונות וסרטונים: הקובץ media-and-videos.xlsx כולל קישור לכל קובץ; הסרטונים עצמם נמצאים "
              "ב-Drive, ב-YouTube או ב-TikTok שלך.",
              "", "Export everything — uallak. Every file here belongs to your business; no key or password "
              "is included. Media and videos are listed with a link to each file."]
    if missing:
        readme += ["", "לא נכללו הפעם (אפשר לנסות שוב בעוד רגע): " + ", ".join(missing)]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", ("﻿" + "\n".join(readme)).encode("utf-8"))
        for name, content in files.items():
            z.writestr(name, content)
    return buffer.getvalue()

@app.get("/api/client/export-all")
def client_export_all(request: Request):
    # Plain `def`: PayPal + ad platforms + Supabase, all blocking
    client_id = _require_session(request)
    content = _export_all_zip(client_id)
    log_activity(client_id, "export_service", "export_all_downloaded", {}, {})
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return Response(content=content, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="uallak-export-all-{stamp}.zip"'})

class OffboardingKitRequest(BaseModel):
    confirm: str = ""     # the client id, typed

_OFFBOARDING_KIT_CHAT = ("הכנו עבורך מסמך העברה עם כל החשבונות והנכסים של העסק, ומה עושים עם כל אחד. "
                         "הסרנו את הגישה של uallak מכל החשבונות שחיברת — שום דבר שלך אצל הספקים לא נמחק. "
                         "את המסמך ואת כל המידע שלך אפשר להוריד בכל רגע בעמוד \"החשבונות והנכסים שלי\".")

@app.post("/api/admin/clients/{client_id}/offboarding-kit")
def admin_offboarding_kit(client_id: int, req: OffboardingKitRequest, request: Request):
    """Admin offboarding kit: the handover document FIRST (a snapshot while
    our access still exists), then our access is removed everywhere through
    the client's own disconnect path. Never deletes the client's data at a
    vendor, never touches billing, status or records — closure/transfer and
    deletion are separate actions. Plain `def`: provider revoke calls."""
    _require_admin(request)
    from core import ownership
    client = get_client(client_id)
    if not client:
        raise HTTPException(status_code=404, detail={"code": "ERR_CLIENT_NOT_FOUND"})
    if (req.confirm or "").strip() != str(client_id):
        raise HTTPException(status_code=400, detail={"code": "ERR_CONFIRM_MISMATCH"})

    doc = ownership.handover(client_id, _DISCONNECT_GROUPS, client)
    html = export_service.print_html(doc["title"], doc["subtitle"], doc["columns"], doc["rows"],
                                     summary=doc["summary"])
    doc_link = ""
    from core import drive_storage
    if drive_storage.configured(client_id):
        try:
            uploaded = _export_doc_to_drive(
                client_id, client, doc["title"],
                export_service.doc_html(doc["title"], doc["subtitle"], doc["columns"], doc["rows"]))
            doc_link = uploaded.get("webViewLink", "")
        except Exception as e:
            print(f"[offboarding_kit] client {client_id}: Google Doc not created: {type(e).__name__}")

    result = ownership.revoke_all(client_id, _DISCONNECT_GROUPS, _disconnect_platform)
    not_confirmed = [r["group"] for r in result["revoked"] if r["provider_revoked"] is False]
    if result["failed"] or not_confirmed:
        alert("client_offboarding", [
            f"client {client_id}: offboarding kit - access removal needs a manual check: "
            f"failed {[f['group'] for f in result['failed']]}, not confirmed at the provider {not_confirmed}"])
    log_activity(client_id, "ownership", "offboarding_kit_created",
                 {"revoked": [r["group"] for r in result["revoked"]],
                  "failed": [f["group"] for f in result["failed"]], "not_confirmed": not_confirmed},
                 {"doc_link": doc_link})
    try:
        log_communication(client_id, "outbound", "dashboard_chat", _OFFBOARDING_KIT_CHAT)
    except Exception as e:
        print(f"[offboarding_kit] client {client_id}: chat note not posted: {type(e).__name__}")
    return {"success": True, "data": {"html": html, "doc_link": doc_link, "revoked": result["revoked"],
                                      "failed": result["failed"], "not_confirmed": not_confirmed}}

# ─── Outreach page (core/outreach_tracker) ───────────────────────────────────
# One row per business the client's Gmail agent found / drafted for / wrote
# to. The client's marks ("replied", "asked to be removed", "bounced") are the
# only way we learn about replies: we hold gmail.send and never read mail.

class OutreachKeysRequest(BaseModel):
    keys: list[str] = []
    mark: str = ""

class OutreachExportRequest(BaseModel):
    format: str = "csv"          # csv | sheets | xlsx | pdf | docx
    status: str = ""
    q: str = ""
    keys: list[str] = []         # the selected rows (else: the filtered ones)
    client_id: int | None = None  # admin export only

_OUTREACH_FORMATS = {
    "csv": ("csv", "text/csv; charset=utf-8"),
    "sheets": ("google-sheets.csv", "text/csv; charset=utf-8"),
    "xlsx": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "docx": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "pdf": (None, "text/html; charset=utf-8"),
}

def _outreach_file(fmt: str, subtitle: str, columns: list, rows: list, summary: list) -> Response:
    """The same rows in every format. No Google API is involved: Sheets/Docs
    open these files by import — no Drive/Sheets/Docs scope."""
    if fmt not in _OUTREACH_FORMATS:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_FORMAT"})
    title = "פניות לעסקים"
    extension, media_type = _OUTREACH_FORMATS[fmt]
    if fmt == "pdf":
        return Response(content=export_service.print_html(title, subtitle, columns, rows, summary=summary),
                        media_type=media_type)
    if fmt in ("csv", "sheets"):
        content = export_service.to_csv(columns, rows, bom=(fmt == "csv"))
    elif fmt == "xlsx":
        content = export_service.to_xlsx(title, columns, rows)
    else:
        content = export_service.to_docx(title, subtitle, columns, rows, summary=summary)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="uallak-outreach-{stamp}.{extension}"'})

@app.get("/api/client/outreach")
def client_outreach(request: Request):
    # Plain `def`: several blocking Supabase reads
    client_id = _require_session(request)
    from core import gmail_agent_plan, outreach_tracker
    data = outreach_tracker.page(client_id)
    return {"success": True, "data": {**data, "in_plan": gmail_agent_plan.entitled(client_id)}}

@app.post("/api/client/outreach/mark")
def client_outreach_mark(req: OutreachKeysRequest, request: Request):
    # No package check on purpose: a client who left the package must still
    # be able to say "asked to be removed"
    client_id = _require_session(request)
    from core import outreach_tracker
    try:
        result = outreach_tracker.mark(client_id, req.keys[:200], req.mark, by="client")
    except outreach_tracker.OutreachError as e:
        raise HTTPException(status_code=503 if e.code == "not_ready" else 400, detail={"code": e.code})
    return {"success": True, "data": result}

@app.post("/api/client/outreach/delete")
def client_outreach_delete(req: OutreachKeysRequest, request: Request):
    client_id = _require_session(request)
    from core import outreach_tracker
    return {"success": True, "data": outreach_tracker.delete(client_id, req.keys[:200])}

@app.post("/api/client/outreach/export")
def client_outreach_export(req: OutreachExportRequest, request: Request):
    # Tenant isolation: rows are built for the SESSION's client only; the
    # selection is applied after that, so another client's key matches nothing
    client_id = _require_session(request)
    from core import outreach_tracker
    data = outreach_tracker.page(client_id)
    rows = outreach_tracker.filter_rows(data["rows"], req.status, req.q, req.keys or None,
                                        client_id=client_id)
    columns, table = outreach_tracker.export_table(rows)
    client = get_client(client_id) or {}
    return _outreach_file(req.format, client.get("business_name") or client.get("name") or "",
                          columns, table, outreach_tracker.summary_lines(rows, data["cap"]))

def _outreach_client_names(rows: list) -> dict:
    names = {}
    for cid in {r["client_id"] for r in rows}:
        client = get_client(cid) or {}
        names[cid] = client.get("business_name") or client.get("name") or ""
    return names

@app.get("/api/admin/outreach")
def admin_outreach(request: Request, client_id: int | None = None):
    _require_admin(request)
    from core import outreach_tracker
    data = outreach_tracker.collect(client_id)
    names = _outreach_client_names(data["rows"])
    for row in data["rows"]:
        row["client_name"] = names.get(row["client_id"], "")
    return {"success": True, "data": {"rows": data["rows"], "gaps": data["gaps"],
                                      "counters": outreach_tracker.counters(data["rows"]),
                                      "sending_enabled": outreach_tracker._sending_enabled()}}

@app.post("/api/admin/outreach/export")
def admin_outreach_export(req: OutreachExportRequest, request: Request):
    _require_admin(request)
    from core import outreach_tracker
    data = outreach_tracker.collect(req.client_id)
    rows = outreach_tracker.filter_rows(data["rows"], req.status, req.q, req.keys or None,
                                        client_id=req.client_id)
    columns, table = outreach_tracker.export_table(rows, admin=True,
                                                   client_names=_outreach_client_names(rows))
    subtitle = f"לקוח #{req.client_id}" if req.client_id else "כל הלקוחות"
    return _outreach_file(req.format, subtitle, columns, table, outreach_tracker.summary_lines(rows))

# ─── Proactive engagement (suggestions, sales alerts, urgent notifications) ──

@app.get("/api/client/suggestions")
def client_suggestions(request: Request):
    client_id = _require_session(request)
    from agents.engagement_agent import get_suggestions
    from core import agent_actions, vendor_names
    from core import home_feed
    pending = [] if _simulating_new(request) else get_suggestions(client_id, status="pending")
    # A few at a time (core/home_feed): ≤ 3 by importance and timing, the rest wait
    released = home_feed.release(pending)
    # Idea cards are written by a model: no tool or vendor name reaches the client (core/vendor_names)
    lang = agent_actions._lang(client_id)
    return {"success": True, "waiting": released["waiting"], "data": [
        {"id": s["id"], "kind": s.get("kind"), "title": vendor_names.scrub(s.get("title") or "", lang),
         "body": vendor_names.scrub(s.get("body") or "", lang), "created_at": s.get("created_at")}
        for s in released["active"]
    ]}

class SuggestionDecideRequest(BaseModel):
    decision: str  # approved | rejected

@app.post("/api/client/suggestions/{suggestion_id}/decide")
async def client_suggestion_decide(suggestion_id: int, req: SuggestionDecideRequest,
                                   request: Request, background_tasks: BackgroundTasks):
    client_id = _require_session(request)
    from agents.engagement_agent import decide_suggestion
    # Approving a media suggestion can kick off generation that takes up to
    # ~10 minutes (media_gen_service polling) - never block this request on
    # it. background_tasks runs the actual work AFTER the response is sent.
    result = decide_suggestion(client_id, suggestion_id, req.decision, background_tasks)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "decide failed"))
    return {"success": True, "data": result}

class ClientProfileRequest(BaseModel):
    owner_gender: str | None = None   # male | female — the client's own one-tap choice in
                                      # the dashboard (never inferred from their name)
    profile_image: str | None = None  # data:image/... URL, resized in the browser before
                                      # upload; "" removes the picture
    language: str | None = None       # he|en|fr|ar|ru — kept in sync with uallakI18n's
                                      # switcher choice; the stored preference outbound
                                      # emails use (no live message to detect language from)
    manager_persona: str | None = None  # johnny|nissim|elinor — the account manager the
                                        # client picked (core/manager_identity)

# ~200KB of base64 ≈ a 150KB image - far more than the browser-side resize
# produces, just a hard stop against arbitrary-size uploads into the DB
MAX_PROFILE_IMAGE_CHARS = 200_000

@app.post("/api/client/profile")
async def client_profile(req: ClientProfileRequest, request: Request):
    client_id = _require_session(request)
    manager = None
    if req.manager_persona is not None:
        # Its own write (manager_identity.change), so a not-yet-migrated
        # column fails THIS choice loudly and never the rest of the profile
        saved = manager_identity.change(client_id, req.manager_persona, by="client")
        if not saved.get("success"):
            raise HTTPException(status_code=400 if saved["code"] == "ERR_MANAGER_UNKNOWN" else 503,
                                detail={"code": saved["code"]})
        manager = saved["manager"]
    changes = {}
    if req.owner_gender is not None:
        if req.owner_gender not in ("male", "female"):
            raise HTTPException(status_code=400, detail="owner_gender must be male|female")
        changes["owner_gender"] = req.owner_gender
    if req.profile_image is not None:
        if req.profile_image and not req.profile_image.startswith("data:image/"):
            raise HTTPException(status_code=400, detail="profile_image must be a data:image/ URL")
        if len(req.profile_image) > MAX_PROFILE_IMAGE_CHARS:
            raise HTTPException(status_code=400, detail="profile_image too large")
        changes["profile_image"] = req.profile_image or None
    if req.language is not None:
        if req.language not in ("he", "en", "fr", "ar", "ru"):
            raise HTTPException(status_code=400, detail="language must be he|en|fr|ar|ru")
        changes["language"] = req.language
    if not changes:
        if manager:
            return {"success": True, "manager": manager}
        raise HTTPException(status_code=400, detail="nothing to update")
    try:
        db.table("clients").update(changes).eq("id", client_id).execute()
    except Exception as e:
        # clients.language may not exist in Supabase yet - retry without it
        # rather than failing the whole request (e.g. a profile_image update
        # bundled in the same call must still succeed)
        if "language" in changes:
            print(f"[client_profile] update without language (column missing?): {e}")
            changes.pop("language")
            if changes:
                db.table("clients").update(changes).eq("id", client_id).execute()
        else:
            raise
    return {"success": True}

@app.get("/api/engagement/weekly", dependencies=_admin_only)
def engagement_weekly():
    # Plain `def`: one blocking LLM call per active client
    from agents.engagement_agent import run_weekly_engagement
    try:
        return {"success": True, "data": run_weekly_engagement()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/engagement/daily", dependencies=_admin_only)
def engagement_daily():
    # RETIRED (folded into /api/engagement/morning): answers, sends nothing
    from agents.engagement_agent import run_daily_engagement
    try:
        return {"success": True, "data": run_daily_engagement()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/engagement/morning", dependencies=_admin_only)
def engagement_morning():
    # Cloud Scheduler 08:30 Asia/Jerusalem Sunday-Friday (scripts/schedule_jobs.sh
    # engagement-morning), after the 08:00 chat rollover. Plain `def`: one LLM
    # call per active client. Idempotent per client per day.
    from agents.engagement_agent import run_morning_briefings
    try:
        return {"success": True, "data": run_morning_briefings()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class WhatsAppNotifyRequest(BaseModel):
    client_id: int
    message: str

@app.post("/api/notify/whatsapp", dependencies=_admin_only)
def notify_whatsapp(req: WhatsAppNotifyRequest):
    # Manual/automation SOS entry point - same ladder as the health scans use
    from agents.engagement_agent import notify_client_urgent
    return {"success": True, "data": notify_client_urgent(req.client_id, req.message)}

# ─── Admin dashboard (browser session, separate from X-Admin-Key) ────────────

def _require_admin(request: Request):
    if not verify_admin_session_token(request.cookies.get("admin_session")):
        raise HTTPException(status_code=401, detail="Not authenticated")

class AdminLoginRequest(BaseModel):
    password: str

@app.post("/api/admin/login")
def admin_login(req: AdminLoginRequest, response: Response):
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    if not admin_password or not secrets.compare_digest(req.password.encode(), admin_password.encode()):
        time.sleep(1)  # cheap brute-force damper (runs in the threadpool, not the event loop)
        raise HTTPException(status_code=401, detail="סיסמה שגויה")
    response.set_cookie(
        key="admin_session",
        value=create_admin_session_token(),
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=7 * 24 * 60 * 60,
        path="/",
    )
    return {"success": True}

@app.post("/api/admin/logout")
async def admin_logout(response: Response):
    response.delete_cookie("admin_session", path="/")
    response.delete_cookie(admin_view.COOKIE, path="/")   # dead without the session anyway
    return {"success": True}

@app.get("/api/admin/overview")
def admin_overview(request: Request):
    _require_admin(request)
    return {"success": True, "data": admin_service.get_overview()}

@app.get("/api/admin/clients")
def admin_clients(request: Request):
    _require_admin(request)
    return {"success": True, "data": admin_service.list_clients_admin()}

# ─── Admin "enter as client" (core/admin_view) ───────────────────────────────
# Read-only view of the client's own dashboard. Sets ONLY the admin_view
# cookie; never a client session, never touches the client's credentials.

@app.post("/api/admin/clients/{client_id}/view-as")
def admin_view_as_start(client_id: int, request: Request, response: Response, mode: str = ""):
    # mode=new_client: the same read-only view, answering as a brand-new client
    # with nothing connected or started (core/new_client_view)
    _require_admin(request)
    from core import new_client_view
    mode = new_client_view.MODE if mode == new_client_view.MODE else ""
    client = get_client(client_id)
    if _locked_out(client):
        raise HTTPException(status_code=404, detail={"code": "ERR_CLIENT_NOT_VIEWABLE"})
    try:
        _admin_view_audit(request, "view_as_start", client_id, f"mode {mode}" if mode else "")
    except admin_view.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})
    response.set_cookie(
        key=admin_view.COOKIE,
        value=create_admin_view_token(client_id, request.cookies.get("admin_session"), mode),
        httponly=True, secure=True, samesite="lax",
        max_age=2 * 60 * 60, path="/",
    )
    return {"success": True, "redirect": "/dashboard/"}

@app.post("/api/admin/view-as/exit")
def admin_view_as_exit(request: Request, response: Response):
    # Always clears the cookie; the stop is audited when there was a live view
    viewed = _admin_view_client(request)
    if viewed is not None:
        try:
            _admin_view_audit(request, "view_as_stop", viewed)
        except admin_view.AuditUnavailable:
            alert("admin_view", [f"client {viewed}: admin view ended but the stop was not audited"])
    response.delete_cookie(admin_view.COOKIE, path="/")
    return {"success": True, "redirect": "/admin/"}

# ─── Model costs: routing + caching per chat turn (core/model_routing) ───────
# Admin session only. Read-only.

# ─── Translation gaps (core/i18n_gaps, /admin/i18n/) ─────────────────────────

@app.get("/api/admin/i18n/gaps")
def admin_i18n_gaps(request: Request):
    _require_admin(request)
    from core import i18n_gaps
    return {"success": True, "data": i18n_gaps.report()}

# ─── Landing pages: admin (core/landing_admin, /admin/landing/) ──────────────

@app.get("/api/admin/landing")
def admin_landing_overview(request: Request):
    _require_admin(request)
    from core import landing_admin
    return {"success": True, "data": landing_admin.overview()}

class AdminLandingUnpublishRequest(BaseModel):
    client_id: int
    page_id: int
    reason: str = ""

@app.post("/api/admin/landing/unpublish")
def admin_landing_unpublish(req: AdminLandingUnpublishRequest, request: Request):
    # Instant: the next visit to the page answers 404.
    _require_admin(request)
    from core import landing_admin
    result = landing_admin.unpublish(req.client_id, req.page_id, req.reason)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail={"code": "ERR_LANDING_NOT_FOUND"})
    return {"success": True}

class AdminLandingRatesRequest(BaseModel):
    ils_per_gb: float
    ils_per_10k_requests: float

@app.post("/api/admin/landing/rates")
def admin_landing_rates(req: AdminLandingRatesRequest, request: Request):
    _require_admin(request)
    from core import landing_admin
    try:
        return {"success": True, "data": landing_admin.set_rates(req.ils_per_gb, req.ils_per_10k_requests)}
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_RATE"})

@app.post("/api/admin/landing/hosting-costs")
def admin_landing_hosting_costs(request: Request):
    _require_admin(request)
    from core import landing_admin
    return {"success": True, "data": landing_admin.record_hosting()}

@app.get("/api/landing/hosting-costs", dependencies=_admin_only)
def cron_landing_hosting_costs():
    # Monthly scheduler twin of the admin button (X-Admin-Key). Once per month.
    from core import landing_admin
    return {"success": True, "data": landing_admin.record_hosting()}

@app.post("/api/admin/landing/backup")
def admin_landing_backup(request: Request):
    _require_admin(request)
    from core import landing_admin
    result = landing_admin.backup()
    return {"success": True, "data": result}

class AdminLandingMigrateRequest(BaseModel):
    backup_sha256: str
    client_id: int = None

@app.post("/api/admin/landing/migrate")
def admin_landing_migrate(req: AdminLandingMigrateRequest, request: Request):
    _require_admin(request)
    from core import landing_admin
    result = landing_admin.migrate(req.backup_sha256, req.client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code", "ERR_MIGRATE_FAILED")})
    return {"success": True, "data": result}

@app.get("/api/admin/spend")
def admin_spend(request: Request, month: str = ""):
    # What was spent this month, per client and per kind, in credits and in money (core/spend). Reads only. The
    # client's page reads the SAME rows through core/governance.credits - credits only.
    _require_admin(request)
    from core import spend
    return {"success": True, "data": spend.admin(month)}

@app.get("/api/admin/model-costs")
def admin_model_costs(request: Request, days: int = 7):
    _require_admin(request)
    from core import chat_rollover, model_routing
    return {"success": True, "data": {"routing": model_routing.summary(days),
                                      "rollover": chat_rollover.stats(days)}}

@app.get("/api/chat/rollover", dependencies=_admin_only)
def chat_rollover_run():
    # Cloud Scheduler: 08:00 Asia/Jerusalem + catch-up runs for windows that
    # were deferred (scripts/schedule_chat_rollover.sh). Idempotent per day.
    from core import chat_rollover
    return {"success": True, "data": chat_rollover.run()}

# ─── The owner's operator (core/operator_agent, docs/OPERATOR.md) ────────────
# Admin session only — never an admin_view (enter-as-client) route, never a
# client session. Tier 1 reads + Tier 2 one-tap actions here; Tier 3 (code)
# steps go through core/operator_changes, which checks the emailed one-time
# code itself (a route cannot skip it). Plain `def`: blocking work.

def _operator_admin(request: Request) -> tuple:
    _require_admin(request)
    fp = admin_session_fingerprint(request.cookies.get("admin_session"))
    return fp, admin_view.who(fp, _request_ip(request))

class OperatorAskRequest(BaseModel):
    message: str = ""
    continue_task: str = ""     # the owner tapped "continue" on a task paused at its budget cap

class OperatorActionRequest(BaseModel):
    params: dict = {}

class OperatorCodeRequest(BaseModel):
    step: str

class OperatorApproveRequest(BaseModel):
    gate_id: str
    code: str

def _operator_error(e) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": e.code, "detail": getattr(e, "detail", "")})

@app.get("/api/admin/operator/status")
def operator_status(request: Request):
    _operator_admin(request)
    from core import cloud_ops, operator_changes, operator_flags, operator_gate, operator_github
    try:
        cloud = cloud_ops.status()
        cloud["watch"] = cloud_ops.deploy_watch(cloud)
    except cloud_ops.CloudOpsUnavailable as e:
        cloud = {"error": e.code, "detail": e.detail}
    try:
        changes = operator_changes.recent(8)
    except Exception:
        changes = []
    return {"success": True, "data": {
        "cloud": cloud, "flags": operator_flags.view(), "changes": changes,
        "github_configured": operator_github.configured(),
        "tier3": {**operator_gate.enabled(), "sent_to": operator_gate.masked_email()}}}

@app.get("/api/admin/operator/presence")
def operator_presence(request: Request, since: str = ""):
    # איציק's badge + proactive rollback line on every admin page (core/operator_presence)
    _operator_admin(request)
    from core import operator_presence
    return {"success": True, "data": operator_presence.snapshot(since)}

@app.get("/api/admin/operator/github-check")
def operator_github_check(request: Request):
    # Tier 1, read-only: nothing is created (core/operator_github.connection_check)
    _operator_admin(request)
    from core import operator_github
    return {"success": True, "data": operator_github.connection_check()}

@app.get("/api/admin/operator/messages")
def operator_messages(request: Request):
    _operator_admin(request)
    from core import operator_agent
    return {"success": True, "data": operator_agent.history()}

# ─── איציק's conversations: archive first, delete only an archived one ───────
# (core/operator_threads). Each is audited BEFORE it happens; the action audit
# and the approval tiers are untouched.
class OperatorThreadDeleteRequest(BaseModel):
    confirm: str = ""

def _thread_error(e):
    return HTTPException(status_code=400, detail={"code": e.code})

@app.get("/api/admin/operator/conversations")
def operator_conversations(request: Request):
    _operator_admin(request)
    from core import operator_threads
    return {"success": True, "data": {"archived": operator_threads.archived(),
                                      "current_started_at": operator_threads.current_started_at()}}

@app.post("/api/admin/operator/conversations/archive")
def operator_conversation_archive(request: Request):
    _, who = _operator_admin(request)
    from core import operator_actions, operator_threads
    try:
        return {"success": True, "data": operator_threads.archive(who)}
    except operator_threads.ThreadError as e:
        raise _thread_error(e)
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.get("/api/admin/operator/conversations/{thread_id}")
def operator_conversation_read(thread_id: str, request: Request):
    _operator_admin(request)
    from core import operator_threads
    try:
        return {"success": True, "data": operator_threads.read(thread_id)}
    except operator_threads.ThreadError as e:
        raise _thread_error(e)

@app.post("/api/admin/operator/conversations/{thread_id}/delete")
def operator_conversation_delete(thread_id: str, req: OperatorThreadDeleteRequest, request: Request):
    _, who = _operator_admin(request)
    from core import operator_actions, operator_threads
    try:
        return {"success": True, "data": operator_threads.delete(thread_id, req.confirm, who)}
    except operator_threads.ThreadError as e:
        raise _thread_error(e)
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.post("/api/admin/operator/ask")
def operator_ask(req: OperatorAskRequest, request: Request):
    _, who = _operator_admin(request)
    from core import operator_agent
    return {"success": True, "data": operator_agent.ask(req.message, who, req.continue_task)}

@app.post("/api/admin/operator/stop")
def operator_stop(request: Request):
    # Stop button / "עצור": the running loop halts BETWEEN steps; a step that
    # started (and any owner-approved PR / deploy / code email) finishes
    _, who = _operator_admin(request)
    from core import operator_agent
    return {"success": True, "data": operator_agent.request_stop(who)}

@app.get("/api/admin/operator/progress")
def operator_progress(request: Request):
    # The running task's progress line + measured time estimate (the chat polls
    # it while it waits for /ask). Read-only.
    _operator_admin(request)
    from core import operator_agent
    return {"success": True, "data": operator_agent.progress()}

# ─── Voice: a real conversation with איציק, and "read this aloud" (core/voice_session, core/voice_meter,
# docs/VOICE.md). ONE BRAIN: the vendor's agent has no model of its own - its model is /api/voice/llm below, which
# runs the real agent and returns the words that are spoken. Stage 1 = the owner's operator only.
class VoiceEndRequest(BaseModel):
    session: str = ""
    conversation_id: str = ""
    marks: list = []          # the page's own time marks of the call (numbers and event names only)

class SpeakRequest(BaseModel):
    message_id: int = 0

class VoiceSetupRequest(BaseModel):
    dry_run: bool = True
    settings: dict = {}
    agent: str = "itzik"      # one agent of core/voice_agents.AGENTS, or "all"

def _voice_error(e) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": e.code, "detail": getattr(e, "detail", "")})

@app.post("/api/admin/operator/voice/start")
def operator_voice_start(request: Request):
    # The signed address AND our token are minted here, after the admin session check. Nothing from the page.
    _, who = _operator_admin(request)
    from core import voice_session
    try:
        return {"success": True, "data": voice_session.start("itzik", who)}
    except voice_session.VoiceError as e:
        raise _voice_error(e)

@app.post("/api/admin/operator/voice/end")
def operator_voice_end(req: VoiceEndRequest, request: Request):
    _, who = _operator_admin(request)
    from core import voice_session
    try:
        return {"success": True, "data": voice_session.end(req.session, who, req.conversation_id)}
    except voice_session.VoiceError as e:
        raise _voice_error(e)

@app.post("/api/admin/operator/speak")
def operator_speak(req: SpeakRequest, request: Request):
    # The page sends a message ID only: the text is read from his stored messages, in his own voice
    _operator_admin(request)
    from core import operator_agent, voice_meter, voice_session
    text = operator_agent.message_text(req.message_id)
    if not text:
        raise HTTPException(status_code=404, detail={"code": "ERR_VOICE_NOTHING_TO_READ"})
    try:
        audio = voice_meter.speak("itzik", text)
    except voice_session.VoiceError as e:
        raise _voice_error(e)
    return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})

@app.get("/api/admin/operator/voice/report")
def operator_voice_report(request: Request):
    _operator_admin(request)
    from core import voice_agents, voice_meter
    return {"success": True, "data": {"report": voice_meter.report(), "status": voice_agents.status()}}

# ─── Agent-to-agent work requests (core/work_requests): who asked whom for what. Admin only; no client route. ───

@app.get("/api/admin/work-requests", dependencies=[Depends(_require_admin_key)])
def admin_work_requests(client_id: int = None, limit: int = 100):
    # scripts/work_requests.sh
    from core import work_requests
    return {"success": True, "data": {"requests": work_requests.listing(client_id, limit), "team": work_requests.domains()}}

@app.get("/api/admin/owed-answers", dependencies=[Depends(_require_admin_key)])
def admin_owed_answers(client_id: int = None):
    # scripts/owed_answers.sh: what agents told clients they are sorting out, and whether a request really stands
    # behind each one (core/operator_history.desk). Reads only.
    from core import operator_history
    return {"success": True, "data": operator_history.desk(client_id)}

@app.get("/api/admin/agent-capabilities/{client_id}", dependencies=[Depends(_require_admin_key)])
def admin_agent_capabilities(client_id: int, action: str = "create_music"):
    # scripts/agent_capabilities.sh: the action list each agent's WRITTEN chat carries for this client right now,
    # and what a voice call can do with each (core/voice_capabilities). Reads only, no model call.
    from core import voice_capabilities
    return {"success": True, "data": voice_capabilities.view(client_id, str(action or "create_music")[:60])}

@app.post("/api/admin/agent-turn-check/{client_id}", dependencies=[Depends(_require_admin_key)])
def admin_agent_turn_check(client_id: int, body: dict = Body(...)):
    # scripts/agent_turn_check.sh: what ONE agent would answer this client right now to one message, in DRY RUN
    # (nothing stored, no card, no alert), and what in his thread could be steering him (core/voice_capabilities).
    # Plain `def`: it runs a real chat turn.
    from agents.support_agent import PERSONAS
    from core import voice_capabilities
    persona = str(body.get("persona") or "media").strip()
    if persona != "general" and persona not in PERSONAS:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_PERSONA"})
    message = str(body.get("message") or "").strip()[:600]
    if not message or not get_client(client_id):
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_REQUEST"})
    return {"success": True, "data": voice_capabilities.turn_check(client_id, persona, message)}

@app.get("/api/admin/operator/work-requests")
def operator_work_requests(request: Request, client_id: int = None, limit: int = 100):
    # the admin page /admin/team/ (the admin session)
    _operator_admin(request)
    from core import operator_changes, work_requests
    from core import technical_escalation
    return {"success": True, "data": {"requests": work_requests.listing(client_id, limit), "team": work_requests.domains(),
                                      "itzik_ships_without_owner": operator_changes.autonomy_enabled(),
                                      "alerts_to_itzik": technical_escalation.counts()}}

@app.get("/api/work-requests/sweep", dependencies=_admin_only)
def work_requests_sweep():
    # Cloud Scheduler, every 5 minutes (scripts/schedule_jobs.sh): a technical problem an agent passed to the
    # operator is worked INSIDE this request (core/technical_escalation.sweep), at most one a call
    from core import operator_stale, technical_escalation
    return {"success": True, "data": {**technical_escalation.sweep(), "stale_approvals": operator_stale.run()}}

@app.get("/api/admin/approvals/sweep", dependencies=[Depends(_require_admin_key)])
def admin_approvals_sweep():
    # scripts/clear_stale_approvals.sh: close NOW every approval that can no longer be completed, and say what closed
    from core import operator_stale
    out = operator_stale.run(by="owner script", force=True)
    return {"success": True, "data": {**out, "report": operator_stale.text(out) if (out.get("codes") or out.get("changes") or out.get("not_closed")) else ""}}

@app.get("/api/admin/voice/report", dependencies=[Depends(_require_admin_key)])
def admin_voice_report():
    # The owner's script (scripts/voice_report.sh): cost per minute, cost per 1,000 characters, turn times
    from core import voice_agents, voice_meter
    return {"success": True, "data": {"report": voice_meter.report(), "status": voice_agents.status()}}

@app.get("/api/admin/voice/trace", dependencies=[Depends(_require_admin_key)])
def admin_voice_trace(client_id: int = None, session: str = "", conversation: str = ""):
    # The owner's script (scripts/voice_trace.sh): ONE call, turn by turn, every part of the wait that was timed.
    # `conversation` = the VENDOR's conversation id (conv_...): the call it belongs to, with what our endpoint returned.
    # Stored rows only: no vendor call, no model call, no write. Numbers and names - never a word that was said.
    from core import voice_trace
    return {"success": True, "data": voice_trace.latest(client_id, session, conversation)}

@app.post("/api/admin/voice/setup", dependencies=[Depends(_require_admin_key)])
def admin_voice_setup(req: VoiceSetupRequest):
    # scripts/voice_setup.sh: builds / updates the vendor-side voice agent from THE template (dry run by default),
    # and sets the voice settings named in core/admin_service (nothing else is writable here)
    from core import admin_service, voice_agents
    allowed = ("voice_daily_minutes_cap", "voice_usd_per_credit", "voice_tts_model", "voice_agent_tts_model",
               "voice_open_client_ids", "usd_per_uallak_credit", "media_usd_per_credit")
    changes = {k: v for k, v in (req.settings or {}).items() if k in allowed}
    if changes:
        admin_service.update_settings(changes)
        for key in changes:
            admin_service._setting_cache.pop(key, None)
    agent = str(req.agent or "itzik").strip().lower()
    if agent == "all":
        every = voice_agents.sync_all(dry_run=bool(req.dry_run))
        return {"success": True, "data": {"settings_saved": sorted(changes), "sync_all": every, "status": voice_agents.status()}}
    return {"success": True, "data": {"settings_saved": sorted(changes), "sync": voice_agents.sync(agent, dry_run=bool(req.dry_run)),
                                      "status": voice_agents.status()}}


class ReviewsCheckRequest(BaseModel):
    client_id: int
    query: str = ""

@app.post("/api/admin/reviews/check", dependencies=[Depends(_require_admin_key)])
def admin_reviews_check(req: ReviewsCheckRequest):
    # scripts/reviews_check.sh: ONE live read of a client's place on Google Maps (core/google_reviews). Nothing is
    # stored but the place id. Costs one to three Place Details requests at list price.
    from core import google_reviews
    return {"success": True, "data": google_reviews.check(int(req.client_id), query=str(req.query or "")[:200])}

@app.post("/api/admin/reviews/trace", dependencies=[Depends(_require_admin_key)])
def admin_reviews_trace(req: ReviewsCheckRequest):
    # scripts/reviews_trace.sh: the exact Text Search bodies we send for this client's business and the raw answers,
    # four ways (core/google_reviews.trace). Nothing is stored. One request is free on the price list, three are not.
    from core import google_reviews
    return {"success": True, "data": google_reviews.trace(int(req.client_id), query=str(req.query or "")[:200])}


# ─── Voice for the CLIENT agents (core/voice_agents.open_for: per client, default client 27 only) ───
# Never trust a client id or an agent named by the page: the client is the SESSION's, and which agent speaks in a
# window is read from the client's own record. A closed client is answered like a missing feature.

class ClientVoiceStartRequest(BaseModel):
    persona: str = "general"

class ClientVoiceCallRequest(BaseModel):
    session: str = ""
    reason: str = ""          # why the line dropped, as the page saw it (a code, never words)
    conversation_id: str = "" # the vendor's id of THIS connection: what the endpoint's log is keyed to
    gaps: list = []           # the page's stopwatch, milliseconds: the client's words ended -> the answer started
    marks: list = []          # the page's own time marks of the call (numbers and event names only)

class ClientSpeakRequest(BaseModel):
    persona: str = "general"
    digest: str = ""          # names one of OUR stored messages to this client; the words are read from the record
    ahead: bool = False       # asked BEFORE a press: made only for a client who played the two messages before it

class ClientPlayedRequest(BaseModel):
    persona: str = "general"
    digest: str = ""
    ms: int = 0               # the page's stopwatch: the press to the first sound
    source: str = ""          # stream | whole | server | device | ahead

def _client_voice(request: Request, persona: str):
    client_id = _require_session(request)
    from core import voice_agents, voice_session
    if not voice_agents.open_for_client(client_id):
        raise HTTPException(status_code=404, detail={"code": "ERR_VOICE_NOT_OPEN"})
    persona = str(persona or "general").strip()
    agent = voice_agents.agent_for(client_id, persona)
    if not agent:
        raise HTTPException(status_code=400, detail={"code": "ERR_UNKNOWN_PERSONA"})
    return client_id, persona, agent, voice_session

@app.get("/api/client/voice/status")
def client_voice_status(request: Request):
    # What the page draws from: nothing at all unless this says open. Staff viewing as the client never get it.
    client_id = _require_session(request)
    from core import voice_agents
    opened = _admin_view_client(request) is None and voice_agents.open_for_client(client_id)
    return {"success": True, "data": {"open": bool(opened)}}

@app.post("/api/client/voice/start")
def client_voice_start(req: ClientVoiceStartRequest, request: Request):
    client_id, persona, agent, voice_session = _client_voice(request, req.persona)
    from core import characterization_hold
    if persona == "general" and characterization_hold.active(client_id):
        # the deep characterization is a written conversation of its own: voice does not cut into it
        raise HTTPException(status_code=409, detail={"code": "ERR_VOICE_NOT_NOW"})
    try:
        return {"success": True, "data": voice_session.start(agent, f"client:{client_id}", client_id)}
    except voice_session.VoiceError as e:
        raise _voice_error(e)

@app.post("/api/client/voice/resume")
def client_voice_resume(req: ClientVoiceCallRequest, request: Request):
    # The line dropped while the client is still in the call: the SAME conversation goes on, with no second greeting
    client_id = _require_session(request)
    from core import voice_session
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_VOICE_NOT_OPEN"})
    try:
        return {"success": True, "data": voice_session.resume(req.session, f"client:{client_id}", req.reason)}
    except voice_session.VoiceError as e:
        raise _voice_error(e)

@app.post("/api/client/voice/pending")
def client_voice_pending(req: ClientVoiceCallRequest, request: Request):
    # Is an answer the agent said he would come back with waiting to be spoken? Also takes the page's stopwatch.
    client_id = _require_session(request)
    from core import voice_session
    try:
        who = f"client:{client_id}"
        if req.conversation_id:
            voice_session.note_conversation_id(req.session, who, req.conversation_id)
        if req.gaps:
            voice_session.note_gaps(req.session, who, req.gaps)
        if req.marks:
            voice_session.note_marks(req.session, who, req.marks)
        return {"success": True, "data": voice_session.pending(req.session, who)}
    except voice_session.VoiceError as e:
        raise _voice_error(e)

class ClientVoiceFailedRequest(BaseModel):
    session: str = ""
    persona: str = "general"
    stage: str = ""           # start | sdk | connect | call - where the page saw it fail
    code: str = ""            # the error's own code / class, never a word of the conversation

@app.post("/api/client/voice/failed")
def client_voice_failed(req: ClientVoiceFailedRequest, request: Request):
    # A call that did not start: kept for the owner and handed to the engineer (core/voice_session.note_failure).
    # The client is told plainly on the page; nothing here is a refusal.
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        return {"success": True, "data": {"kept": False}}
    from core import voice_session
    return {"success": True, "data": voice_session.note_failure(client_id, req.persona, req.session, req.stage, req.code)}

@app.post("/api/client/voice/end")
def client_voice_end(req: VoiceEndRequest, request: Request):
    client_id = _require_session(request)
    from core import voice_session
    try:
        if req.marks:
            voice_session.note_marks(req.session, f"client:{client_id}", req.marks)
        return {"success": True, "data": voice_session.end(req.session, f"client:{client_id}", req.conversation_id)}
    except voice_session.VoiceError as e:
        raise _voice_error(e)

@app.post("/api/client/voice/speak")
def client_voice_speak(req: ClientSpeakRequest, request: Request):
    client_id, persona, agent, voice_session = _client_voice(request, req.persona)
    from core import voice_meter
    text = voice_session.client_message_text(client_id, persona, req.digest)
    if not text:
        raise HTTPException(status_code=404, detail={"code": "ERR_VOICE_NOTHING_TO_READ"})
    if req.ahead and not voice_meter.may_prepare(client_id, persona, req.digest):
        return Response(status_code=204)                     # not a listener: nothing is made in advance
    from fastapi.responses import StreamingResponse
    try:
        # answered from the FIRST piece of audio, not from the whole file (core/voice_meter.speak_stream)
        pieces, source = voice_meter.speak_stream(agent, text, client_id, ahead=bool(req.ahead))
    except voice_session.VoiceError as e:
        raise _voice_error(e)
    return StreamingResponse(pieces, media_type="audio/mpeg",
                             headers={"Cache-Control": "private, no-store", "X-Voice-Source": source, "X-Accel-Buffering": "no"})

@app.post("/api/client/voice/played")
def client_voice_played(req: ClientPlayedRequest, request: Request):
    # The client heard one of our messages: what the ahead rule stands on, and his page's own measure of the wait
    client_id, persona, agent, voice_session = _client_voice(request, req.persona)
    from core import voice_meter
    return {"success": True, "data": {"noted": voice_meter.note_played(client_id, persona, req.digest, req.ms, str(req.source or "")[:12])}}

def _voice_client_brain(client_id: int, persona: str, text: str) -> dict:
    """ONE BRAIN: a spoken turn of a client agent is the chat endpoint's own turn - the same guards, the same
    history, the same reply checks - run under core/voice_mode (set by the caller), where nothing is decided."""
    import inspect
    import threading
    from core import characterization_hold
    tasks = BackgroundTasks()
    # THE TURN IS TIMED FROM THE INSIDE (2026-12-12): a spoken turn does not pass through the chat route that opens the
    # timing row, so until now its stages, model calls and data reads were never recorded - the trace of a call said
    # how long the agent's turn took and nothing about where. Opened and closed here, stored like a written turn's.
    from core import chat_timing
    token = chat_timing.start(client_id, (persona or "general").strip())
    chat_timing.flag("voice", True)
    try:
        with characterization_hold.passing():
            out = _client_chat_turn(ClientChatRequest(message=text, persona=persona), client_id, tasks) or {}
    finally:
        tasks.add_task(chat_timing.store, chat_timing.finish(token))

    def after():
        for task in tasks.tasks:
            try:
                if not inspect.iscoroutinefunction(task.func):
                    task.func(*task.args, **task.kwargs)
            except Exception as e:
                print(f"[voice] a task after a spoken turn failed ({type(e).__name__})")
    threading.Thread(target=after, name="voice-after-turn", daemon=True).start()
    # the chat's own timing row of THIS turn (stages, model calls, data reads): read from the task that stores it,
    # so a spoken turn can be laid out part by part (core/voice_trace). Measurement only.
    timing = None
    try:
        from core import chat_timing
        timing = next((t.args[0] for t in tasks.tasks if t.func is chat_timing.store and t.args), None)
    except Exception:
        timing = None
    return {"reply": out.get("reply") or "", "cards": [c for c in (out.get("action"), out.get("next_card")) if c], "timing": timing,
            # why a turn came back with no words (core/voice_session keeps it on the turn's trace)
            **({"covered": True} if out.get("covered") else {}), **({"limited": out.get("limited")} if out.get("limited") else {})}

try:
    from core import voice_session as _voice_session_boot
    _voice_session_boot.set_client_brain(_voice_client_brain)
except Exception as _e:
    print(f"[voice] the client agents' brain was not registered ({type(_e).__name__})")

def _voice_llm(request: Request, body: dict):
    # PUBLIC by necessity (the vendor calls it), so it carries its own two locks: the header secret the vendor's
    # agent was configured with, and OUR signed token for this one conversation (core/voice_session.authorize).
    # A cookie, a client id or an agent name in the request is never read.
    # WHAT WE RETURNED IS WRITTEN DOWN for every call (voice_session.answered / refused): status, bytes, empty or not,
    # time to the first byte, keyed to the vendor's conversation id - one `[voice_llm]` line and the call's own row.
    import time as _time
    from fastapi.responses import StreamingResponse
    from core import voice_session
    arrived = _time.time()
    try:
        sid, row, _ = voice_session.authorize(request.headers.get(voice_session.HEADER, ""), body)
    except voice_session.VoiceError as e:
        voice_session.refused(e.code, body)
        raise HTTPException(status_code=401, detail={"code": e.code})
    return StreamingResponse(voice_session.answered(sid, row, body, arrived), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"})

@app.post("/api/voice/llm/hold")
def voice_llm_hold(request: Request, body: dict = Body(...)):
    # The service's call to ITSELF (core/voice_session._hold): a request that stays open while a spoken turn is still
    # being answered, so the answer is written although its own call ended. The header secret is its lock; it
    # returns nothing of the conversation.
    import hmac as _hmac
    from core import voice_session
    if not _hmac.compare_digest(str(request.headers.get(voice_session.HEADER, "")), voice_session.llm_secret()):
        raise HTTPException(status_code=401, detail={"code": "ERR_VOICE_CALLER"})
    return {"success": True, "data": voice_session.hold_wait(str((body or {}).get("session") or "")[:64])}

@app.post("/api/voice/llm/v1/chat/completions")
def voice_llm_v1(request: Request, body: dict = Body(...)):
    return _voice_llm(request, body)

@app.post("/api/voice/llm/chat/completions")
def voice_llm(request: Request, body: dict = Body(...)):
    return _voice_llm(request, body)

@app.get("/api/admin/operator/ideas")
def operator_ideas(request: Request):
    # The improvement ideas איציק raised (core/operator_insight). Read-only.
    _operator_admin(request)
    from core import operator_insight
    return {"success": True, "data": {"ideas": operator_insight.ideas(), "memory": operator_insight.task_memory()}}

@app.post("/api/admin/operator/ideas/{idea_id}/{status}")
def operator_idea_status(idea_id: str, status: str, request: Request):
    # The owner marks an idea done / dismissed / open again. His notebook only.
    _operator_admin(request)
    from core import operator_insight
    out = operator_insight.set_idea_status(idea_id, status)
    if not out.get("saved"):
        raise HTTPException(status_code=400, detail=out.get("error") or "not_saved")
    return {"success": True, "data": out}

@app.get("/api/admin/operator/metrics")
def operator_metrics(request: Request):
    # Response time, model and cost per operator message (reply rows' meta)
    _operator_admin(request)
    from core import operator_agent
    return {"success": True, "data": operator_agent.metrics()}

@app.post("/api/admin/operator/actions/{name}")
def operator_action(name: str, req: OperatorActionRequest, request: Request):
    # Tier 2: runs NOW on the owner's tap, audited before it runs
    _, who = _operator_admin(request)
    from core import operator_actions
    try:
        return {"success": True, "data": operator_actions.run(name, req.params, who)}
    except operator_actions.ActionError as e:
        raise _operator_error(e)
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.get("/api/admin/operator/history")
def operator_history_view(request: Request, whom: str = "", client_id: int = None, limit: int = 150):
    # What the operator did, when and with whom (core/operator_history): read only, the admin session
    _operator_admin(request)
    from core import operator_history
    return {"success": True, "data": operator_history.view(limit, whom, client_id)}

@app.get("/api/admin/operator/repairs")
def operator_repairs(request: Request, client_id: int = None, limit: int = 100, only_open: bool = False):
    # Every fault from the moment it appeared to the moment it closed, with what the fix cost (core/repair_history):
    # all clients, or one. Read only, the admin session.
    _operator_admin(request)
    from core import repair_history
    return {"success": True, "data": repair_history.view(client_id, limit, only_open)}

@app.get("/api/admin/operator/audit")
def operator_audit(request: Request):
    _operator_admin(request)
    from core import operator_actions
    return {"success": True, "data": {"audit": operator_actions.recent_audit(),
                                      "failed_notifications": operator_actions.failed_notifications()}}

@app.get("/api/admin/operator/changes/{change_id}")
def operator_change(change_id: str, request: Request):
    _operator_admin(request)
    from core import operator_changes
    try:
        return {"success": True, "data": operator_changes.refresh_deploy(change_id)}
    except operator_changes.ChangeError as e:
        raise _operator_error(e)

@app.get("/api/admin/operator/changes/{change_id}/progress")
def operator_change_progress(change_id: str, request: Request):
    _operator_admin(request)
    # Read only: what the approval card polls to keep the owner posted (tests running, merged, deploying)
    from core import operator_changes
    try:
        return {"success": True, "data": operator_changes.progress(change_id)}
    except operator_changes.ChangeError as e:
        raise _operator_error(e)

@app.post("/api/admin/operator/changes/{change_id}/request-code")
def operator_change_code(change_id: str, req: OperatorCodeRequest, request: Request):
    fp, who = _operator_admin(request)
    from core import operator_actions, operator_agent, operator_changes, operator_gate
    try:
        with operator_agent.irreversible_step("שליחת קוד האישור במייל"):
            return {"success": True, "data": operator_changes.request_code(change_id, req.step, fp, who)}
    except (operator_changes.ChangeError, operator_gate.GateError) as e:
        raise _operator_error(e)
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.post("/api/admin/operator/changes/{change_id}/open-pr")
def operator_change_open_pr(change_id: str, req: OperatorApproveRequest, request: Request):
    fp, who = _operator_admin(request)
    from core import operator_actions, operator_agent, operator_changes, operator_github
    try:
        with operator_agent.irreversible_step("פתיחת ה-PR ב-GitHub"):
            return {"success": True, "data": operator_changes.open_pr(change_id, req.gate_id, req.code, fp, who)}
    except operator_changes.ChangeError as e:
        raise _operator_error(e)
    except operator_github.GitHubError as e:
        raise HTTPException(status_code=502, detail={"code": f"ERR_GITHUB_{e.code}", "detail": e.detail})
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.post("/api/admin/operator/changes/{change_id}/merge-deploy")
def operator_change_merge_deploy(change_id: str, req: OperatorApproveRequest, request: Request):
    fp, who = _operator_admin(request)
    from core import operator_actions, operator_agent, operator_changes, operator_github
    try:
        with operator_agent.irreversible_step("המיזוג והפריסה לייצור"):
            return {"success": True, "data": operator_changes.merge_and_deploy(change_id, req.gate_id, req.code,
                                                                               fp, who)}
    except operator_changes.ChangeError as e:
        raise _operator_error(e)
    except operator_github.GitHubError as e:
        raise HTTPException(status_code=502, detail={"code": f"ERR_GITHUB_{e.code}", "detail": e.detail})
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.post("/api/admin/operator/changes/{change_id}/close")
def operator_change_close(change_id: str, request: Request):
    fp, who = _operator_admin(request)
    # The owner withdraws a change from its card (the same function איציק's close_change runs): the PR is closed on
    # GitHub, then the change, then its operator/<id> branch is deleted. No code: nothing reaches master by closing.
    from core import operator_actions, operator_agent, operator_changes, operator_github
    try:
        with operator_agent.irreversible_step(operator_changes.OTHERS_HE["close_step"]):
            out = operator_changes.close_change(change_id, "closed by the owner from the card", who)
        return {"success": True, "data": {**out, "change": operator_changes.public(operator_changes.get(change_id))}}
    except operator_changes.ChangeError as e:
        raise _operator_error(e)
    except operator_github.GitHubError as e:
        raise HTTPException(status_code=502, detail={"code": f"ERR_GITHUB_{e.code}", "detail": e.detail})
    except operator_actions.AuditUnavailable:
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

@app.get("/api/admin/running-build", dependencies=[Depends(_require_admin_key)])
def admin_running_build():
    # scripts/deploy.sh, BEFORE it deploys: the commit production runs now (its BUILD_COMMIT stamp) and every change
    # of the operator that is merged to master and NOT running (the next deploy would carry it). Reads only.
    import os as _os
    from core import cloud_ops, operator_changes
    held = []
    try:
        held = [{k: c.get(k) for k in ("id", "title", "status", "merge_sha")}
                for c in operator_changes.recent(60) if c.get("status") in ("deploy_failed", "deploy_held") and c.get("merge_sha")]
    except Exception as e:
        print(f"[running-build] operator changes not read ({type(e).__name__})")
    return {"success": True, "data": {"commit": cloud_ops.running_commit(), "revision": _os.environ.get("K_REVISION", ""),
                                      "merged_not_deployed": held}}

@app.get("/api/admin/autonomy/state", dependencies=[Depends(_require_admin_key)])
def admin_autonomy_state(hours: int = 48):
    # scripts/itzik_state.sh: is the switch live IN THIS RUNNING VERSION, every autonomous step and refusal in the
    # audit, what runs vs master, the operator's changes and his open pull requests / branches on GitHub. Reads only.
    from core import operator_actions, operator_changes, operator_github, technical_escalation
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    since = (_dt.now(_tz.utc) - _td(hours=max(1, min(int(hours), 24 * 14)))).isoformat()
    out = {"autonomy_live_in_this_version": operator_changes.autonomy_enabled(), "since": since}
    try:
        rows = operator_actions.recent_audit(500)
        out["autonomous_audit"] = [r for r in rows if str(r.get("at") or "") >= since[:19]
                                   and ("AUTONOMOUS" in r["entry"] or "CLOSED" in r["entry"] or "withdraw" in r["entry"])]
        out["refusals"] = [r for r in out["autonomous_audit"] if "REFUSED" in r["entry"]]
    except Exception as e:
        out["audit_error"] = type(e).__name__
    try:
        out["escalations"] = technical_escalation.counts()
    except Exception as e:
        out["escalations_error"] = type(e).__name__
    out["what_is_running"] = operator_changes.undeployed(fresh=True)
    try:
        keep = ("id", "title", "status", "pr_number", "pr_url", "branch", "branch_deleted", "merge_sha", "error",
                "closed_reason", "autonomous", "updated_at")
        out["changes"] = [{k: c.get(k) for k in keep} for c in operator_changes.recent(40)]
    except Exception as e:
        out["changes_error"] = type(e).__name__
    try:
        out["open_prs"] = operator_github.open_operator_prs()
        out["branches"] = operator_github.operator_branches()
    except Exception as e:
        out["github_error"] = getattr(e, "code", type(e).__name__)
    return {"success": True, "data": out}

@app.get("/api/admin/view-as/audit")
def admin_view_as_audit(request: Request, limit: int = 100):
    _require_admin(request)
    try:
        return {"success": True, "data": admin_view.recent(max(1, min(int(limit), 500)))}
    except Exception as e:
        print(f"[admin_view] audit read failed: {type(e).__name__}")
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})

class AdminNewClientRequest(BaseModel):
    name: str
    email: str
    phone: str = ""
    business_name: str = ""
    services: list = []        # keys of client_auth.GRANTABLE_SERVICES
    builds_site: bool = False  # grant the new-site build (real InstaWP cost to uallak)
    language: str = "he"
    send_invite: bool = True

@app.post("/api/admin/clients/new")
def admin_new_client(req: AdminNewClientRequest, request: Request):
    """The admin dashboard's "New Client": a billing-exempt account (uallak's
    own business, internal use) that skips PayPal entirely. Same dashboard and
    connection cards as a paying client - the services grant is what the
    package-derived checks read (see core/client_auth)."""
    _require_admin(request)
    try:
        result = client_auth.create_exempt_client(req.name, req.email, req.phone, req.business_name,
                                                  req.services, req.builds_site, req.language)
    except client_auth.AuthNotReadyError as e:
        raise _auth_not_ready(e)
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result)
    client = result["client"]
    invited = False
    if req.send_invite:
        try:
            from core.email_service import send_account_setup_invite
            send_account_setup_invite(client["email"], client.get("name", ""), client["id"], "welcome")
            invited = True
        except Exception as e:
            print(f"[admin_new_client] invite email failed for client {client['id']}: {e}")
    return {"success": True, "data": {"client": public_client(client), "invite_sent": invited}}

class AdminClientServicesRequest(BaseModel):
    services: list = []        # keys of client_auth.GRANTABLE_SERVICES - the WHOLE set the account should have

@app.get("/api/admin/clients/{client_id}/services")
def admin_client_services(client_id: int, request: Request):
    """What the package gates read for this client, and why: the purchase (or
    the owner's grant), each upgrade row and how it was read, the owner's edit,
    the result, and what each gate answers. Reads only."""
    _require_admin(request)
    from core import package_services
    return {"success": True, "data": package_services.view(client_id)}

@app.put("/api/admin/clients/{client_id}/services")
def admin_client_services_set(client_id: int, req: AdminClientServicesRequest, request: Request):
    """The owner sets which services the account has - the ONE step by which a
    service enters a package after the day it was bought (an upgrade closed by
    hand, a test account's rehearsal). It changes what the gates read; it
    never bills, never touches a connection and never starts anything."""
    _require_admin(request)
    from core import package_services
    try:
        return {"success": True, "data": package_services.set_services(client_id, req.services)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": str(e)})

@app.post("/api/admin/clients/{client_id}/password-reset")
def admin_client_password_reset(client_id: int, request: Request):
    """Clears the client's password, signs them out everywhere, and emails a
    link to set a new one. The admin never sets or sees a password."""
    _require_admin(request)
    client = get_client(client_id)
    if not client or client.get("status") in OFFBOARDED_STATUSES or not client.get("email"):
        raise HTTPException(status_code=404, detail="Client not found or has no email")
    try:
        client_auth.admin_reset_password(client)
    except client_auth.AuthNotReadyError as e:
        raise _auth_not_ready(e)
    from core.email_service import send_account_setup_invite
    try:
        send_account_setup_invite(client["email"], client.get("name", ""), client_id, "reset")
    except Exception as e:
        # The reset itself landed; say plainly that the email didn't
        return {"success": True, "data": {"email_sent": False, "error": str(e)}}
    return {"success": True, "data": {"email_sent": True}}

# ─── CRM: leads with source attribution ──────────────────────────────────────
# Browser-session guarded like the rest of the admin dashboard, NOT X-Admin-Key
# (the existing /api/leads above is the server-to-server one and stays as is).

@app.get("/api/admin/leads")
def admin_leads(request: Request):
    _require_admin(request)
    return {"success": True, "data": lead_tracking.list_leads()}

@app.get("/api/admin/platform-usage")
def admin_platform_usage(request: Request):
    # uallak's OWN infrastructure-cost signal. Deliberately not joined to the
    # client lead-volume tiers anywhere: a client's tier is value-based and
    # says nothing about what they cost us to serve.
    _require_admin(request)
    from core.lead_volume import get_platform_usage
    return {"success": True, "data": get_platform_usage()}

# ─── uallak's own operating costs (admin-only, never client-facing) ──────────

@app.get("/api/admin/operating-costs")
def admin_operating_costs(request: Request):
    # "What am I actually spending" across every service uallak pays for.
    # Distinct from /api/admin/overview (revenue+margin) and from budget_agent
    # (one client's picture). Plain `def`: blocking Supabase reads.
    _require_admin(request)
    from core.operating_costs import get_operating_costs
    data = get_operating_costs()
    # The Supabase footprint is the usage half of the Supabase cost line — shown
    # beside it rather than duplicated, and never fatal if it can't be measured.
    try:
        from core.lead_volume import get_platform_usage
        data["supabase_usage"] = get_platform_usage()
    except Exception as e:
        print(f"[api] supabase usage unavailable for cost view: {e}")
        data["supabase_usage"] = None
    return {"success": True, "data": data}

class OperatingCostRequest(BaseModel):
    amount_ils: float
    cadence: str = "monthly"   # 'monthly' | 'yearly'
    note: str = ""

@app.put("/api/admin/operating-costs/{service_key}")
def admin_set_operating_cost(request: Request, service_key: str, req: OperatingCostRequest):
    # Only MANUALLY maintained services are writable — a measured or derived
    # number must never be overridable by hand, or the label stops meaning
    # anything (operating_costs.set_manual_cost enforces this).
    _require_admin(request)
    from core.operating_costs import set_manual_cost
    result = set_manual_cost(service_key, req.amount_ils, req.cadence, req.note)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result)
    return {"success": True, "data": result}

# ─── Anthropic credits widget (admin session only, core/anthropic_credits) ───
# Our own measured Claude spend vs. the balance the owner types after a top-up.
# No Anthropic call, no key. Warn only — never stops an agent.

class CreditsBalanceRequest(BaseModel):
    balance_usd: float
    note: str = ""

class CreditsThresholdsRequest(BaseModel):
    yellow_days: float
    red_days: float

def _credits_who(request: Request) -> str:
    return admin_view.who(admin_session_fingerprint(request.cookies.get("admin_session")),
                          _request_ip(request))

@app.get("/api/admin/credits")
def admin_credits(request: Request):
    _require_admin(request)
    from core import anthropic_credits
    try:
        data = anthropic_credits.check()
    except Exception as e:
        print(f"[credits] estimate failed: {type(e).__name__}: {str(e)[:200]}")
        raise HTTPException(status_code=500, detail={"code": "ERR_CREDITS_UNAVAILABLE"})
    data["history"] = anthropic_credits.history(5)
    return {"success": True, "data": data}

@app.post("/api/admin/credits/balance")
def admin_credits_balance(request: Request, req: CreditsBalanceRequest):
    _require_admin(request)
    from core import anthropic_credits
    try:
        anthropic_credits.record_balance(req.balance_usd, req.note, _credits_who(request))
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_AMOUNT", "detail": str(e)})
    except anthropic_credits.MigrationPending:
        raise HTTPException(status_code=503, detail={"code": "ERR_MIGRATION_PENDING"})
    return {"success": True, "data": anthropic_credits.check()}

@app.put("/api/admin/credits/thresholds")
def admin_credits_thresholds(request: Request, req: CreditsThresholdsRequest):
    _require_admin(request)
    from core import anthropic_credits
    try:
        anthropic_credits.set_thresholds(req.yellow_days, req.red_days, _credits_who(request))
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_THRESHOLDS", "detail": str(e)})
    except Exception as e:
        print(f"[credits] thresholds not saved: {type(e).__name__}")
        raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})
    return {"success": True, "data": anthropic_credits.check()}

# ─── Client governance (core/governance, knowledge/client-governance.md) ─────
@app.get("/api/client/governance")
def client_governance(request: Request):
    # The main page's block: credits in plain sight, the two lanes on SEPARATE
    # lines, the week waiting for approval, the evening the client picked
    client_id = _require_session(request)
    from core import governance
    return {"success": True, "data": governance.client_view(client_id, _client_lang(client_id))}

class GovernanceDayRequest(BaseModel):
    day: str

@app.post("/api/client/governance/sync-day")
def client_governance_sync_day(req: GovernanceDayRequest, request: Request):
    client_id = _require_session(request)
    from core import governance
    try:
        governance.set_sync_day(client_id, req.day)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "bad_day"})
    except Exception:
        raise HTTPException(status_code=503, detail={"code": "storage"})
    log_activity(client_id, "client", "weekly_sync_day_set", f"The client chose {req.day} for the weekly sync")
    return {"success": True, "data": governance.client_view(client_id, _client_lang(client_id))}

@app.post("/api/client/governance/approve-week")
def client_governance_approve_week(request: Request):
    # The client's approval of the week as presented. It publishes NOTHING:
    # every item still passes its own gate in the Social tab.
    client_id = _require_session(request)
    from core import governance
    try:
        governance.approve_sync(client_id, "client")
    except LookupError:
        raise HTTPException(status_code=404, detail={"code": "nothing_to_approve"})
    except Exception:
        raise HTTPException(status_code=503, detail={"code": "storage"})
    log_activity(client_id, "client", "weekly_sync_approved", "The client approved the weekly sync")
    return {"success": True, "data": governance.client_view(client_id, _client_lang(client_id))}

@app.get("/api/admin/governance/{client_id}")
def admin_governance(client_id: int, request: Request):
    _require_admin(request)
    from core import governance
    return {"success": True, "data": governance.admin_view(client_id)}

class GovernanceOnBehalfRequest(BaseModel):
    by: str = ""

@app.post("/api/admin/governance/{client_id}/approve-sync")
def admin_governance_approve_sync(client_id: int, req: GovernanceOnBehalfRequest, request: Request):
    # The owner approves the week ON THE CLIENT'S BEHALF (client-governance §4,
    # a silent client). Audited; the client's page says it was approved for them.
    _require_admin(request)
    from core import governance
    who = (req.by or "").strip()[:40] or "manager"
    try:
        sync = governance.approve_sync(client_id, f"owner:{who}")
    except LookupError:
        raise HTTPException(status_code=404, detail={"code": "nothing_to_approve"})
    except Exception:
        raise HTTPException(status_code=503, detail={"code": "storage"})
    alert("governance", [f"client {client_id}: the weekly sync of {sync.get('week')} was approved on the client's behalf by {who}"])
    log_activity(client_id, "governance", "weekly_sync_approved_on_behalf",
                 f"The weekly sync of {sync.get('week')} was approved on your behalf by the uallak manager")
    return {"success": True, "data": governance.admin_view(client_id)}

@app.get("/api/governance/weekly-sync", dependencies=_admin_only)
def governance_weekly_sync():
    # Cloud Scheduler (X-Admin-Key, scripts/schedule_jobs.sh), twice a day:
    # presents what is due on each client's evening, escalates a silent week
    from core import governance
    return {"success": True, "data": governance.run_due()}

@app.get("/api/credits/check", dependencies=_admin_only)
def credits_check():
    # Hourly Cloud Scheduler job (X-Admin-Key, scripts/schedule_jobs.sh): the
    # threshold notice also reaches the owner when no admin page is open
    from core import anthropic_credits
    view = anthropic_credits.check()
    return {"success": True, "data": {"status": view["status"], "days_left": view["days_left"],
                                      "notified": view.get("notified", False)}}

@app.get("/api/admin/chat-timing")
def admin_chat_timing(request: Request, days: int = 7):
    # Per-message chat timing (core/chat_timing): avg / p90 per client, the
    # slowest recent turns, the dominant stage. Read-only; /admin/models/.
    _require_admin(request)
    from core import chat_timing
    return {"success": True, "data": chat_timing.summary(days=max(1, min(int(days or 7), 30)))}

@app.get("/api/admin/frustration-alerts")
def admin_frustration_alerts(request: Request, status: str = "open"):
    # The bell on every admin page (dashboard/assets/frustration-widget.js)
    _require_admin(request)
    from core import frustration
    return {"success": True, "data": frustration.list_alerts(status if status in ("open", "handled", "all") else "open")}

# ─── TikTok uploads as durable jobs (core/tiktok_uploads) ────────────────────

@app.get("/api/tiktok/uploads/run", dependencies=_admin_only)
def tiktok_uploads_run():
    # Cloud Scheduler, every minute (scripts/schedule_jobs.sh): moves every
    # due upload forward inside THIS request (budget under the proxy timeout),
    # progress saved per chunk — no background work, no always-on instance
    import time as _time
    from core import drive_pull, tiktok_uploads
    started = _time.monotonic()
    # A post production whose own request never arrived: handed to one again
    # (pickup and recovery only — a run is never a step of this tick)
    try:
        from core import agent_actions
        drives = agent_actions.drive_due()
    except Exception as e:
        drives = {"error": type(e).__name__}
    data = tiktok_uploads.run_due()
    data["action_drive"] = drives
    # Pull-from-Drive jobs ride the same minute (no new scheduler job): what
    # is left of the request's budget, at most 60 s (core/drive_pull)
    left = min(60.0, tiktok_uploads.TICK_BUDGET_S + 30 - (_time.monotonic() - started))
    try:
        data["drive_pull"] = drive_pull.run_due(left) if left > 15 else {"skipped": "no budget left"}
    except Exception as e:
        data["drive_pull"] = {"error": type(e).__name__}
    # Connected-folder indexing (core/drive_assets) rides the same minute too:
    # whatever budget is still left, at most 60 s (the daily scan's remainder)
    left = min(60.0, tiktok_uploads.TICK_BUDGET_S + 30 - (_time.monotonic() - started))
    try:
        from core import drive_assets
        data["drive_assets"] = drive_assets.run_due(left) if left > 25 else {"skipped": "no budget left"}
    except Exception as e:
        data["drive_assets"] = {"error": type(e).__name__}
    # Brand-brief drafts queued at onboarding (core/brand_brief): what is left
    left = tiktok_uploads.TICK_BUDGET_S + 30 - (_time.monotonic() - started)
    try:
        from core import brand_brief
        data["brand_brief"] = brand_brief.run_due(left) if left > 75 else {"skipped": "no budget left"}
    except Exception as e:
        data["brand_brief"] = {"error": type(e).__name__}
    # Intake deadlines (core/intake_sla): a draft not created within the hour, a draft waiting for
    # approval more than a day, a proposal build that never came back. At most once per 10 minutes.
    try:
        from core import intake_sla
        data["intake_sla"] = intake_sla.sweep()
    except Exception as e:
        data["intake_sla"] = {"error": type(e).__name__}
    # A commercial opening the account manager owes a client (core/manager_initiative): a specialist
    # promised he would come back with pricing — he opens it in the main chat here if he has not yet
    left = min(40.0, tiktok_uploads.TICK_BUDGET_S + 30 - (_time.monotonic() - started))
    try:
        from core import manager_initiative
        data["manager_initiative"] = manager_initiative.run_due(left) if left > 10 else {"skipped": "no budget left"}
    except Exception as e:
        data["manager_initiative"] = {"error": type(e).__name__}
    # The client-side backup (core/drive_backup): approved produced files → the
    # client's own "uallak" folder. What is left of the budget, at most 40 s
    left = min(40.0, tiktok_uploads.TICK_BUDGET_S + 30 - (_time.monotonic() - started))
    try:
        from core import drive_backup
        data["drive_backup"] = drive_backup.run_due(left) if left > 10 else {"skipped": "no budget left"}
    except Exception as e:
        data["drive_backup"] = {"error": type(e).__name__}
    return {"success": True, "data": data}

@app.get("/api/admin/tiktok-uploads")
def admin_tiktok_uploads(request: Request, status: str = "awaiting_admin"):
    # The bell's approvals (dashboard/assets/frustration-widget.js). Never the upload_url
    _require_admin(request)
    from core import tiktok_uploads
    if status == "awaiting_admin":
        jobs = tiktok_uploads.pending_approvals()
    else:
        jobs = tiktok_uploads.admin_view(status if status in ("open", "all", "failed", "done", "declined") else "open")
    return {"success": True, "data": {"jobs": jobs}}

@app.post("/api/admin/tiktok-uploads/{client_id}/{job_id}/{decision}")
def admin_tiktok_upload_decide(request: Request, client_id: int, job_id: str, decision: str):
    # The owner's Approve (final: no further cap or question) / Decline (the
    # client is told plainly in chat). POST + admin session only — the email's
    # links just open the admin page.
    _require_admin(request)
    if decision not in ("approve", "decline") or not re.fullmatch(r"[0-9a-f]{6,32}", job_id or ""):
        raise HTTPException(status_code=400, detail={"code": "ERR_BAD_REQUEST"})
    from core import tiktok_uploads
    result = tiktok_uploads.decide(client_id, job_id, decision, _credits_who(request))
    if result.get("error") == "not_found":
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    if result.get("error") == "already_decided":
        raise HTTPException(status_code=409, detail={"code": "ERR_ALREADY_DECIDED"})
    return {"success": True, "data": result}

@app.post("/api/admin/frustration-alerts/{alert_id}/handled")
def admin_frustration_handled(request: Request, alert_id: int):
    _require_admin(request)
    from core import frustration
    try:
        ok = frustration.mark_handled(alert_id, _credits_who(request))
    except Exception as e:
        print(f"[frustration] mark handled failed: {type(e).__name__}")
        raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
    if not ok:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    return {"success": True}

@app.get("/api/admin/leads/{lead_id}")
def admin_lead_detail(request: Request, lead_id: str):
    _require_admin(request)
    data = lead_tracking.get_lead(lead_id)
    if not data:
        raise HTTPException(status_code=404, detail="lead not found")
    return {"success": True, "data": data}

class AdminLeadStatusRequest(BaseModel):
    status: str   # in_progress | converted | declined ('declined' is the manual one)

@app.post("/api/admin/leads/{lead_id}/status")
def admin_lead_status(request: Request, lead_id: str, req: AdminLeadStatusRequest):
    _require_admin(request)
    result = lead_tracking.set_status(lead_id, req.status)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "bad status"))
    return {"success": True, "data": result}

class ManagerChoiceRequest(BaseModel):
    manager: str   # johnny|nissim|elinor (core/manager_identity)

def _manager_payload(client_id: int) -> dict:
    client = get_client(client_id) or {}
    lang = client.get("language") or "he"
    return {"manager": manager_identity.for_client(client, lang), "options": manager_identity.options(lang)}

def _manager_change(client_id: int, key: str, by: str) -> dict:
    saved = manager_identity.change(client_id, key, by=by)
    if not saved.get("success"):
        raise HTTPException(status_code=400 if saved["code"] == "ERR_MANAGER_UNKNOWN" else 503,
                            detail={"code": saved["code"]})
    return {"success": True, "data": _manager_payload(client_id)}

@app.get("/api/client/manager")
def client_manager(request: Request):
    # The settings switcher (and an open dashboard tab catching up after a
    # switch made on /profile/): the current manager + the three options
    client_id = _require_session(request)
    return {"success": True, "data": _manager_payload(client_id)}

@app.post("/api/client/manager")
def client_manager_change(req: ManagerChoiceRequest, request: Request):
    return _manager_change(_require_session(request), req.manager, "client")

@app.get("/api/admin/clients/{client_id}/manager")
def admin_client_manager(client_id: int, request: Request):
    _require_admin(request)
    return {"success": True, "data": _manager_payload(client_id)}

@app.post("/api/admin/clients/{client_id}/manager")
def admin_client_manager_change(client_id: int, req: ManagerChoiceRequest, request: Request):
    # Support cases: staff set it from the Control Room. Logged by="staff"
    # (the admin session has no per-person identity)
    _require_admin(request)
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    return _manager_change(client_id, req.manager, "staff")

@app.get("/api/admin/clients/{client_id}")
def admin_client_detail(client_id: int, request: Request):
    _require_admin(request)
    data = admin_service.get_client_admin(client_id)
    if not data:
        raise HTTPException(status_code=404, detail="Client not found")
    return {"success": True, "data": data}

class AdminMessageRequest(BaseModel):
    text: str

@app.post("/api/admin/clients/{client_id}/message")
def admin_send_chat_message(client_id: int, req: AdminMessageRequest, request: Request):
    _require_admin(request)
    # Lands in the client's dashboard support-chat history (same channel the
    # support agent writes to), so they see it next time they open the chat
    entry = log_communication(client_id, "outbound", "dashboard_chat", req.text)
    return {"success": True, "data": entry}

@app.get("/api/admin/clients/{client_id}/budget")
def admin_client_budget(client_id: int, request: Request):
    """The full per-client financial picture (budget_agent) - our own
    numbers reused from admin_service, real ad spend, and honestly-labeled
    client-paid external tool visibility. Heavier than /api/admin/clients/{id}
    (live ad-platform calls, cached client-side in the agents), fetched as
    its own lazy-loaded drawer section."""
    _require_admin(request)
    from agents.budget_agent import get_financial_picture
    data = get_financial_picture(client_id)
    if not data.get("available"):
        raise HTTPException(status_code=404, detail="No financial picture available for this client")
    return {"success": True, "data": data}

@app.get("/api/admin/clients/{client_id}/budget/trend")
def admin_client_budget_trend(client_id: int, request: Request):
    _require_admin(request)
    from agents.budget_agent import get_trend
    return {"success": True, "data": get_trend(client_id)}

@app.post("/api/admin/clients/{client_id}/budget/narrative")
def admin_client_budget_narrative(client_id: int, request: Request):
    """On-demand only (not run automatically in the weekly scan) - burns one
    Claude call, so the drawer's narrative button fetches it lazily rather
    than every drawer-open generating one."""
    _require_admin(request)
    from agents.budget_agent import generate_narrative
    return {"success": True, "data": generate_narrative(client_id)}

# ─── Control Room (core/control_room) — admin browser session only ──────────
# Its own area of the admin dashboard. The admin<->agent chat lives in the
# admin_agent_chat table, never in anything the client's chat or data export
# reads; nothing here has a WhatsApp path.

@app.get("/api/admin/control-room")
def admin_control_room_list(request: Request):
    _require_admin(request)
    from core import control_room
    return {"success": True, "data": control_room.list_overview()}

@app.get("/api/admin/control-room/{client_id}")
def admin_control_room_client(client_id: int, request: Request):
    _require_admin(request)
    from core import control_room
    data = control_room.client_view(client_id)
    if not data:
        raise HTTPException(status_code=404, detail="Client not found")
    return {"success": True, "data": data}

@app.get("/api/admin/control-room/{client_id}/timeline")
def admin_control_room_timeline(client_id: int, request: Request, days: int = 30, subject: str = ""):
    # The client's activity as ONE timeline (core/client_timeline): the "פעילות" tab and each subject tab's history.
    # Reads only, from the stores that already hold each event.
    _require_admin(request)
    from core import client_timeline
    if subject and subject not in client_timeline.SUBJECTS:
        raise HTTPException(status_code=400, detail="unknown subject")
    return {"success": True, "data": client_timeline.build(client_id, days=days, subject=subject)}

@app.get("/api/admin/control-room/{client_id}/budget")
def admin_control_room_budget(client_id: int, request: Request):
    # Lazy: live ad-platform reads (cached in the ad agents), kept off the
    # main view so the page paints before Google/Meta answer
    _require_admin(request)
    from core import control_room
    return {"success": True, "data": control_room.budget_split(client_id)}

@app.get("/api/admin/control-room/{client_id}/repairs")
def admin_control_room_repairs(client_id: int, request: Request):
    # THIS client's repair history (core/repair_history): what broke, who raised it, who handled it, how long it
    # sat, the state now, what the fix changed and what it cost. Its own lazy endpoint, like the costs: nothing of
    # it is in client_view, so no fault or cost figure reaches a chat prompt. Read only.
    _require_admin(request)
    from core import repair_history
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    return {"success": True, "data": repair_history.view(client_id, 200)}

@app.get("/api/admin/control-room/{client_id}/costs")
def admin_control_room_costs(client_id: int, request: Request):
    # What this client has cost us, by category and by action (core/
    # cost_tracker.client_cost_view). Its own lazy endpoint: cost figures stay
    # out of client_view, which grounds the Control Room chat — no cost
    # information in any chat prompt.
    _require_admin(request)
    from core.cost_tracker import client_cost_view
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    return {"success": True, "data": client_cost_view(client_id)}

@app.get("/api/admin/control-room/{client_id}/article-drafts")
def admin_control_room_article_drafts(client_id: int, request: Request, post_id: int = 0):
    # Review surface for articles the system wrote: the recorded pipeline
    # findings (language, translation plugin, links, placeholders, image
    # ideas) per draft, and with post_id the draft's FULL current text read
    # live from WordPress. Only post ids WE created for this client.
    _require_admin(request)
    rows = (db.table("client_activity").select("details,result,created_at")
            .eq("client_id", client_id).eq("agent_name", "seo_agent")
            .eq("action_type", "seo_article_generated")
            .order("created_at", desc=True).limit(20).execute().data or [])
    drafts = [{"post_id": (r.get("result") or {}).get("post_id"), "created_at": r.get("created_at"),
               **(r.get("details") or {})} for r in rows]
    if not post_id:
        return {"success": True, "data": drafts}
    if post_id not in {d["post_id"] for d in drafts}:
        raise HTTPException(status_code=404, detail="not a draft this system created for this client")
    from agents.website_agent import _creds, _get_connection
    from core import wordpress_service as wp
    site_url, username, app_password = _creds(_get_connection(client_id))
    try:
        post = wp.get_content(site_url, username, app_password, "post", post_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"WordPress read failed: {e}")
    return {"success": True, "data": {
        "post_id": post_id, "status": post.get("status"), "slug": post.get("slug"),
        "title": (post.get("title") or {}).get("raw", ""),
        "excerpt": (post.get("excerpt") or {}).get("raw", ""),
        "content_html": (post.get("content") or {}).get("raw", ""),
        "pipeline": next(d for d in drafts if d["post_id"] == post_id)}}

class ClientSettingsUpdate(BaseModel):
    changes: dict = {}
    reset: list = []

@app.get("/api/admin/control-room/{client_id}/settings")
def admin_control_room_settings(client_id: int, request: Request):
    # Per-client limits (core/client_settings): article cap, package check,
    # repeat-topic block, auto articles, revision cap
    _require_admin(request)
    from core import client_settings
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    return {"success": True, "data": client_settings.view(client_id)}

@app.post("/api/admin/control-room/{client_id}/settings")
def admin_control_room_settings_update(client_id: int, req: ClientSettingsUpdate, request: Request):
    _require_admin(request)
    from core import client_settings
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    try:
        return {"success": True, "data": client_settings.update(client_id, req.changes, req.reset)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/admin/control-room/{client_id}/chat")
def admin_control_room_chat_history(client_id: int, request: Request, persona: str = "general"):
    _require_admin(request)
    from core import control_room
    return {"success": True, "data": control_room.chat_history(client_id, persona)}

@app.post("/api/admin/control-room/{client_id}/drive-self-test")
def admin_control_room_drive_self_test(client_id: int, request: Request):
    # Proves the client's media folder is USABLE (folder, upload, list,
    # delete, link) - the calls generation and delivery make - and names the
    # exact fix when a step fails. Plain `def`: Drive HTTP calls.
    _require_admin(request)
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    from agents.media_agent import drive_self_test
    try:
        return {"success": True, "data": drive_self_test(client_id)}
    except Exception as e:
        # Each step already catches its own Drive error; this is anything
        # outside them (config/import/DB). Reported as a failed step so the
        # admin sees the reason in place, never a bare 500.
        import traceback
        traceback.print_exc()
        return {"success": True, "data": {"ok": False, "folder_link": "", "steps": [
            {"step": "self-test setup", "ok": False, "reason": "other",
             "fix": "Unexpected error before the Drive calls ran — see the Cloud Run log.",
             "error": f"{type(e).__name__}: {str(e)[:300]}"}]}}

class AdminConfigureConversionRequest(BaseModel):
    ga4_measurement_id: str = ""  # optional — falls back to the id detected on the site
    dry_run: bool = False
    expected_plan_signature: str = ""

@app.post("/api/admin/control-room/{client_id}/configure-conversion")
def admin_control_room_configure_conversion(client_id: int, req: AdminConfigureConversionRequest,
                                            request: Request):
    # Browser-session twin of /api/website/configure-conversion, which is
    # X-Admin-Key only - same function, same refusals, same dry run. The
    # page runs the dry run first and publishes only the plan it showed
    # (expected_plan_signature). Logged as gtm_publish_without_card.
    # Plain `def`: multiple GTM API calls.
    _require_admin(request)
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    from agents.website_agent import configure_lead_conversion, plan_lead_conversion
    if req.dry_run:
        result = plan_lead_conversion(client_id, req.ga4_measurement_id)
    else:
        result = configure_lead_conversion(
            client_id, req.ga4_measurement_id, via="control_room",
            expected_plan={"signature": req.expected_plan_signature} if req.expected_plan_signature else None)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

# ─── Tag Manager history + rollback point (admin, READ-ONLY) ─────────────────
# docs/GTM-SAFETY.md. Never a token, never a tag body — names, versions, who.

@app.get("/api/admin/gtm/history/{client_id}")
def admin_gtm_history(client_id: int, request: Request):
    _require_admin(request)
    from agents.website_agent import gtm_history, gtm_live_review, gtm_rollback_point
    return {"success": True, "data": {"history": gtm_history(client_id),
                                      "rollback_point": gtm_rollback_point(client_id),
                                      # one live read: existing store tags + tags needing review
                                      "live_review": gtm_live_review(client_id)}}

@app.get("/api/admin/gtm/overview")
def admin_gtm_overview(request: Request):
    # Per client with a Tag Manager connection: the container (name +
    # GTM-XXXX, from gtm_connection's cached view), the last publish and the
    # saved rollback point. Read-only; one slow client never blanks the rest.
    _require_admin(request)
    from agents.website_agent import GTM_PLATFORM, gtm_rollback_point
    from core import gtm_connection
    rows = (db.table("client_accounts").select("client_id,account_id,status")
            .eq("platform", GTM_PLATFORM).eq("status", "active").execute().data or [])
    out = []
    for row in sorted(rows, key=lambda r: int(r.get("client_id") or 0)):
        cid = int(row.get("client_id") or 0)
        item = {"client_id": cid, "container_path": row.get("account_id") or "", "container": {},
                "match": "", "last_publish": {}, "error": ""}
        try:
            client = get_client(cid) or {}
            item["client_name"] = client.get("business_name") or client.get("name") or ""
            view = gtm_connection.connection_view(cid) or {}
            item["container"] = {k: (view.get("container") or {}).get(k, "")
                                 for k in ("name", "public_id", "account_name")}
            item["match"] = view.get("match", "")
            item["last_publish"] = gtm_rollback_point(cid)
        except Exception as e:
            item["error"] = type(e).__name__
        out.append(item)
    return {"success": True, "data": {"clients": out}}

# ─── Google verification demo: one-click writes on an INTERNAL test client ───
# The fallback buttons. core/verification_demo holds the implementation and
# the internal-client refusal; the Control Room chat reaches the same two
# functions through core/agent_actions.

@app.post("/api/admin/control-room/{client_id}/demo/google-ads-campaign")
def admin_demo_google_ads_campaign(client_id: int, request: Request):
    # Plain `def`: one blocking googleAds:mutate
    _require_admin(request)
    from core import verification_demo
    try:
        return {"success": True, "data": verification_demo.create_test_campaign(client_id)}
    except verification_demo.DemoRefused as e:
        raise HTTPException(status_code=e.status, detail=e.detail)

@app.post("/api/admin/control-room/{client_id}/demo/youtube-upload")
def admin_demo_youtube_upload(client_id: int, request: Request):
    # Plain `def`: Drive download + resumable YouTube upload
    _require_admin(request)
    from core import verification_demo
    try:
        return {"success": True, "data": verification_demo.upload_test_video(client_id)}
    except verification_demo.DemoRefused as e:
        raise HTTPException(status_code=e.status, detail=e.detail)

# ─── Agent actions: the human click that runs what an agent proposed ────────
# core/agent_actions. The proposal (action + params) was stored server-side
# when the agent proposed it; the browser sends only its id and the decision,
# so there are no params here to tamper with. Who may decide is checked from
# the row (approver) against the caller (client session / admin session).

class ActionDecisionRequest(BaseModel):
    decision: str   # approve | cancel
    # Admin "enter as client" only: the explicit "this is a staff action" mark
    staff_action: bool = False
    # A card with several ways to approve (agent_actions.card_choices): the
    # option clicked, re-checked against the stored proposal
    choice: str = ""

@app.get("/api/client/actions")
def client_open_actions(request: Request, persona: str = "general"):
    # The window re-shows its open cards after a reload (history has the text)
    client_id = _require_session(request)
    if _simulating_new(request):
        return {"success": True, "data": []}          # day one: no cards (core/new_client_view)
    from core import agent_actions
    return {"success": True, "data": agent_actions.open_cards(client_id, actor="client",
                                                              persona=(persona or "general").strip())}

@app.get("/api/client/actions/{proposal_id}")
def client_action_status(proposal_id: int, request: Request):
    # A progress card polls this until the slow action finished; another
    # client's proposal is answered exactly like a missing one
    client_id = _require_session(request)
    from core import agent_actions
    view = agent_actions.status_card(proposal_id, client_id)
    if not view:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return {"success": True, "data": view}

# Agent-character poses asked for in the chat (agent_actions
# generate_character_poses): the result's image behind OUR path (this
# account's request only), and keep / discard — the SAME save_candidate /
# discard_candidate as /admin/characters/. The team's own (internal) accounts
# only, as the action itself.
def _pose_request_internal(client_id: int):
    if (get_client(client_id) or {}).get("billing_exempt") is not True:
        raise HTTPException(status_code=404, detail={"code": "not_found"})

@app.get("/api/client/characters/poses/{request_id}/{cand_id}")
def client_pose_image(request_id: str, cand_id: str, request: Request):
    client_id = _require_session(request)
    _pose_request_internal(client_id)
    from core import agent_characters
    try:
        src = agent_characters.request_image(client_id, request_id, cand_id)
    except ValueError:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    # our kept Drive copy — an old chat message keeps its image after the provider's link expires
    return _serve_pose_image(src)

@app.post("/api/client/characters/poses/{request_id}/{cand_id}/{verb}")
def client_pose_decide(request_id: str, cand_id: str, verb: str, request: Request):
    client_id = _require_session(request)
    _pose_request_internal(client_id)
    if verb not in ("keep", "discard"):
        raise HTTPException(status_code=400, detail={"code": "bad_decision"})
    from core import agent_characters
    try:
        view = agent_characters.request_decide(client_id, request_id, cand_id, verb)
    except agent_characters.BackgroundNotRemoved:
        return {"success": False, "code": "background", "data": agent_characters.request_view(request_id)}
    except (ValueError, agent_characters.CharacterUnavailable) as e:
        return {"success": False, "code": "refused", "message": str(e)[:200]}
    except Exception as e:
        print(f"[characters] pose {verb} from the chat failed: {type(e).__name__}: {str(e)[:200]}")
        return {"success": False, "code": "failed"}
    view.pop("client_id", None)
    return {"success": True, "data": view}

# ─── Avatars (client page "אווטרים", docs/AVATARS.md) ────────────────────────
# Part A: the uallak agents' pose libraries. The CLIENT approves the poses
# their posts may use — one, several, all — and one client's decision never
# touches another's (agent_characters.decide_poses, per client_id).

def _client_lang(client_id: int) -> str:
    try:
        from core import agent_actions
        return agent_actions._lang(client_id)
    except Exception:
        return "he"

class PoseDecisionRequest(BaseModel):
    pose_ids: list = []
    verdict: str = ""

# ─── The client's branding page "מיתוג" (core/brand_page — the brand brief, not a new store) ───
def _brand_fail(e, lang: str):
    from core import brand_page
    status = 413 if e.code == "too_big" else 404 if e.code == "not_found" else 503 if e.code == "storage" else 400
    raise HTTPException(status_code=status, detail={"code": e.code, "message": brand_page.error_text(e.code, lang)})

@app.get("/api/client/brand-identity")
def client_brand_identity(request: Request):
    client_id = _require_session(request)
    from core import brand_page, brand_voice
    lang = _client_lang(client_id)
    brand_voice.ensure_shown(client_id, lang)          # the brief's tone tags in the client's language: once per change, never raises
    return {"success": True, "data": brand_page.view(client_id, lang)}

class BrandColorsRequest(BaseModel):
    variants: list[dict] = []

@app.post("/api/client/brand-identity/colors")
def client_brand_identity_colors(req: BrandColorsRequest, request: Request):
    client_id = _require_session(request)
    from core import brand_page
    lang = _client_lang(client_id)
    try:
        brand_page.save_colors(client_id, req.variants)
    except brand_page.BrandPageError as e:
        _brand_fail(e, lang)
    log_activity(client_id, "client", "brand_colors_set", "The client set the brand colours on the branding page")
    return {"success": True, "data": brand_page.view(client_id, lang)}

class BrandTextRequest(BaseModel):
    text: str = ""

# The SYSTEM chooses the brand font; the client approves it or asks for something else.
# No route takes a font name from the client (knowledge/client-governance.md).
@app.post("/api/client/brand-identity/typefaces/approve")
def client_brand_identity_typefaces_approve(request: Request):
    client_id = _require_session(request)
    from core import brand_page
    lang = _client_lang(client_id)
    try:
        chosen = brand_page.approve_typefaces(client_id)
    except brand_page.BrandPageError as e:
        _brand_fail(e, lang)
    log_activity(client_id, "client", "brand_typefaces_approved",
                 f"The client approved the brand fonts the system chose: {chosen['headline']} / {chosen['body']}")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.post("/api/client/brand-identity/typefaces/other")
def client_brand_identity_typefaces_other(req: BrandTextRequest, request: Request):
    client_id = _require_session(request)
    from core import brand_page
    lang = _client_lang(client_id)
    try:
        got = brand_page.ask_other_typeface(client_id, req.text, lang)
    except brand_page.BrandPageError as e:
        _brand_fail(e, lang)
    log_activity(client_id, "client", "brand_typefaces_other_asked", "The client asked for a different brand font on the branding page")
    return {"success": True, "message": got["message"], "data": brand_page.view(client_id, lang)}

# The client approves what we understood about them: THE grant of the system's authority
# (governance §1, core/brief_approval). Not in READ_ENDPOINTS: staff viewing as the client cannot.
@app.post("/api/client/brand-identity/approve")
def client_brand_identity_approve(request: Request):
    client_id = _require_session(request)
    from core import brand_brief, brand_page, brief_approval
    lang = _client_lang(client_id)
    try:
        brief_approval.approve_by_client(client_id)
    except brand_brief.BriefError as e:
        raise HTTPException(status_code=400, detail={"code": str(e)})
    log_activity(client_id, "client", "brand_brief_approved", "The client approved what the team understood about the business (branding page)")
    return {"success": True, "data": brand_page.view(client_id, lang)}

# The client does not edit the tone (it is the system's work). ONE question is theirs:
# what may never be said about them — a hard constraint on every text (core/brand_voice).
@app.post("/api/client/brand-identity/never-say")
def client_brand_identity_never_say(req: BrandTextRequest, request: Request):
    client_id = _require_session(request)
    from core import brand_page
    lang = _client_lang(client_id)
    try:
        brand_page.save_never_say(client_id, req.text)
    except brand_page.BrandPageError as e:
        _brand_fail(e, lang)
    log_activity(client_id, "client", "brand_never_say_set", "The client set what may never be said about the business (branding page)")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.post("/api/client/brand-identity/upload")
async def client_brand_identity_upload(request: Request, version: str = "asset"):
    # Raw body (no python-multipart in the image); the file's name in a header
    from urllib.parse import unquote
    from starlette.concurrency import run_in_threadpool
    from core import brand_page
    client_id = _require_session(request)
    lang = _client_lang(client_id)
    body = await request.body()
    name = unquote(request.headers.get("x-file-name") or "")
    try:
        row = await run_in_threadpool(brand_page.upload, client_id, version, name, body)
    except brand_page.BrandPageError as e:
        _brand_fail(e, lang)
    log_activity(client_id, "client", "brand_file_uploaded", f"The client uploaded a branding file ({row['version']})")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.post("/api/client/brand-identity/file/{file_id}/delete")
def client_brand_identity_file_delete(file_id: str, request: Request):
    client_id = _require_session(request)
    from core import brand_page
    lang = _client_lang(client_id)
    try:
        brand_page.delete(client_id, file_id)
    except brand_page.BrandPageError as e:
        _brand_fail(e, lang)
    log_activity(client_id, "client", "brand_file_deleted", "The client deleted a branding file")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.get("/api/client/brand-identity/file/{file_id}")
def client_brand_identity_file(file_id: str, request: Request):
    # The client's own logo, shown as an <img>. An SVG goes out under the
    # mockups' script-less sandbox CSP; a PDF only as a download.
    client_id = _require_session(request)
    from core import brand_mockups, brand_page
    try:
        content, mime = brand_page.file_bytes(client_id, file_id)
    except Exception:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    if mime == "image/svg+xml":
        headers.update(brand_mockups.page_headers())
    elif mime == "application/pdf":
        headers["Content-Disposition"] = "attachment"
    return Response(content=content, media_type=mime, headers=headers)

# ─── Brand fonts (core/brand_fonts): the client's own typeface, and the page's pictures ───
def _font_fail(e, lang: str):
    from core import brand_page
    status = 413 if e.code == "too_big" else 404 if e.code == "not_found" else 503 if e.code in ("storage", "font_tools") else 400
    raise HTTPException(status_code=status, detail={"code": e.code, "message": brand_page.error_text(e.code, lang)})

@app.post("/api/client/brand-identity/font/upload")
async def client_brand_identity_font_upload(request: Request, rights: int = 0):
    # Raw body (no python-multipart in the image). The file is checked, converted
    # and stored; the answer carries the plain-words report (Hebrew coverage,
    # weights, variable instancing, the rights log). rights=1 = the client ticked
    # the confirmation — recorded with its date; it is a log, never a gate.
    from urllib.parse import unquote
    from starlette.concurrency import run_in_threadpool
    from core import brand_fonts, brand_page
    client_id = _require_session(request)
    lang = _client_lang(client_id)
    body = await request.body()
    name = unquote(request.headers.get("x-file-name") or "")
    try:
        got = await run_in_threadpool(brand_fonts.add_upload, client_id, name, body, bool(rights), lang)
    except brand_fonts.FontError as e:
        _font_fail(e, lang)
    log_activity(client_id, "client", "brand_font_uploaded",
                 f"The client uploaded a brand font ({got['font']['family']}; Hebrew: {'yes' if got['font']['hebrew'] else 'no'}; "
                 f"rights confirmed: {'yes' if got['font']['rights_confirmed'] else 'not yet'})")
    return {"success": True, "data": brand_page.view(client_id, lang), "font_report": got}

@app.post("/api/client/brand-identity/font/{font_id}/rights")
def client_brand_identity_font_rights(font_id: str, request: Request):
    client_id = _require_session(request)
    from core import brand_fonts, brand_page
    lang = _client_lang(client_id)
    try:
        rec = brand_fonts.confirm_rights(client_id, font_id)
    except brand_fonts.FontError as e:
        _font_fail(e, lang)
    log_activity(client_id, "client", "brand_font_rights_confirmed",
                 f"The client confirmed the right to use the font {rec.get('family')} in published material")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.post("/api/client/brand-identity/font/{font_id}/delete")
def client_brand_identity_font_delete(font_id: str, request: Request):
    client_id = _require_session(request)
    from core import brand_fonts, brand_page
    lang = _client_lang(client_id)
    try:
        brand_fonts.delete_upload(client_id, font_id)
    except brand_fonts.FontError as e:
        _font_fail(e, lang)
    log_activity(client_id, "client", "brand_font_deleted", "The client deleted a brand font")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.get("/api/client/brand-identity/font-sample")
def client_brand_identity_font_sample(request: Request, family: str = "", weight: int = 400):
    # A font shown as itself: a Hebrew line drawn by the slide renderer with
    # THAT face only (404 when we cannot draw with it — never another font's letters)
    client_id = _require_session(request)
    from core import brand_fonts
    try:
        png = brand_fonts.sample_png(client_id, family[:80], max(100, min(900, int(weight))))
    except brand_fonts.FontError:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

# ─── What a branding package would add (core/brand_package) ───
def _package_fail(e, lang: str):
    from core import brand_package
    status = 404 if e.code in ("not_found", "bad_section") else 409 if e.code == "sample_used" else 503 if e.code == "sample_unavailable" else 400
    raise HTTPException(status_code=status, detail={"code": e.code, "message": brand_package.error_text(e.code, lang)})

@app.post("/api/client/brand-identity/package/{section}/sample")
def client_brand_package_sample(section: str, request: Request, confirm: int = 0):
    # ONE real sample of this section, drawn from the client's own brand — only on
    # their explicit request, and only with confirm=1 (the page showed the credit
    # cost first). A second request for the same section is refused. Every request
    # is logged for the owner (a buying signal).
    client_id = _require_session(request)
    from core import brand_package, brand_page
    lang = _client_lang(client_id)
    try:
        made = brand_package.request_sample(client_id, section[:40], bool(confirm), lang)
    except brand_package.PackageError as e:
        _package_fail(e, lang)
    log_activity(client_id, "client", "brand_package_sample_requested", f"The client requested a branding-package sample: {made['section']}")
    return {"success": True, "data": brand_page.view(client_id, lang)}

@app.get("/api/client/brand-identity/package/{section}/sample")
def client_brand_package_sample_image(section: str, request: Request):
    client_id = _require_session(request)
    from core import brand_package
    try:
        png = brand_package.sample_png(client_id, section[:40])
    except brand_package.PackageError as e:
        _package_fail(e, _client_lang(client_id))
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

@app.post("/api/client/brand-identity/package/{section}/ask")
def client_brand_package_ask(section: str, request: Request):
    # "Ask Johnny about it": a tracked team request a person answers — never a price from code
    client_id = _require_session(request)
    from core import brand_package, brand_page
    lang = _client_lang(client_id)
    try:
        got = brand_package.ask(client_id, section[:40], lang)
    except brand_package.PackageError as e:
        _package_fail(e, lang)
    log_activity(client_id, "client", "brand_package_question", f"The client asked about the branding package: {section[:40]}")
    return {"success": True, "message": got["message"], "data": brand_page.view(client_id, lang)}

@app.post("/api/client/brand-identity/assessment/dismiss")
def client_brand_identity_assessment_dismiss(request: Request):
    # The one friendly note (client-governance §7): dismissed once, it never returns
    client_id = _require_session(request)
    from core import brand_page
    try:
        brand_page.dismiss_assessment(client_id)
    except Exception:
        raise HTTPException(status_code=503, detail={"code": "storage"})
    return {"success": True}

# ─── The Google page "גוגל" (core/google_page, docs/GOOGLE-PAGE.md, 2026-11-28) ─
# Five sections under governance §9. Plain `def`: the numbers are a Google read
# (cached by its own reader); everything else is our own data.

@app.get("/api/client/google")
def client_google(request: Request):
    client_id = _require_session(request)
    from core import google_page
    # staff viewing as the client reads only: the last good figures are not rewritten by a look
    return {"success": True, "data": google_page.view(client_id, _client_lang(client_id),
                                                      remember=_admin_view_client(request) is None)}

class GoogleFlagRequest(BaseModel):
    campaign: str = ""
    term: str = ""
    reason: str = ""

@app.post("/api/client/google/flag")
def client_google_flag(req: GoogleFlagRequest, request: Request):
    # The client's note on ONE search phrase. It changes nothing in the account: it waits for Yoav, who decides.
    client_id = _require_session(request)
    from core import google_page
    lang = _client_lang(client_id)
    try:
        google_page.flag(client_id, req.campaign, req.term, req.reason)
    except google_page.PageError as e:
        raise HTTPException(status_code=503 if e.code == "storage" else 400,
                            detail={"code": e.code, "message": google_page.error_text(e.code, lang)})
    log_activity(client_id, "client", "google_phrase_flagged", "The client left a note on a search phrase on the Google page")
    return {"success": True, "data": google_page.view(client_id, lang)}

def _stored_google_report(client_id: int, report_id: str) -> dict:
    from core import google_page
    try:
        found = google_page.report(client_id, report_id)
    except Exception as e:
        print(f"[google_page] client {client_id}: stored report unreadable ({type(e).__name__})")
        raise HTTPException(status_code=503, detail={"code": "ERR_UNAVAILABLE"})
    if not found:
        raise HTTPException(status_code=404, detail={"code": "ERR_NOT_FOUND"})
    return found

@app.get("/api/client/google/report/{report_id}/view")
def client_google_report_view(report_id: str, request: Request):
    # One kept report as a printable page (the browser's print makes the file)
    client_id = _require_session(request)
    from core import export_service, google_page
    lang = _client_lang(client_id)
    table = google_page.report_table(_stored_google_report(client_id, report_id), lang, client_id)
    page = export_service.print_html(table["title"], table["subtitle"], table["columns"], table["rows"],
                                     rtl=table["rtl"], lang=lang, summary=table["summary"])
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})

@app.get("/api/client/google/report/{report_id}/export")
def client_google_report_export(report_id: str, request: Request):
    # The same kept report as a Word file (core/export_service). No model, no Google call.
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    from core import export_service, google_page
    table = google_page.report_table(_stored_google_report(client_id, report_id), _client_lang(client_id), client_id)
    body = export_service.to_docx(table["title"], table["subtitle"], table["columns"], table["rows"],
                                  summary=table["summary"], rtl=table["rtl"])
    return Response(content=body, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": 'attachment; filename="google-report.docx"', "Cache-Control": "no-store"})

@app.get("/api/client/avatars")
def client_avatars(request: Request):
    client_id = _require_session(request)
    from core import agent_characters
    from core import business_avatars
    return {"success": True, "data": {"team": agent_characters.client_team(client_id, _client_lang(client_id)),
                                      "request_max": agent_characters.MAX_REQUEST_POSES,
                                      "business": business_avatars.view(client_id)}}

@app.get("/api/client/avatars/pose/{pose_id}/thumb")
def client_avatar_pose_thumb(pose_id: str, request: Request):
    client_id = _require_session(request)
    from core import agent_characters
    if not agent_characters.POSE_ID_RE.match(pose_id):
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    try:
        content = agent_characters.client_pose_thumb(client_id, pose_id)
    except Exception:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

@app.post("/api/client/avatars/poses/decide")
def client_avatar_poses_decide(req: PoseDecisionRequest, request: Request):
    client_id = _require_session(request)
    if _admin_view_client(request) is not None:          # the decision is the client's own
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})
    from core import agent_characters, slide_design
    if req.verdict not in agent_characters.VERDICTS or not req.pose_ids or len(req.pose_ids) > 500:
        raise HTTPException(status_code=400, detail={"code": "bad_decision"})
    try:
        out = agent_characters.decide_poses(client_id, [str(p) for p in req.pose_ids], req.verdict)
    except Exception as e:
        print(f"[avatars] client {client_id}: pose decision failed: {type(e).__name__}: {str(e)[:200]}")
        return {"success": False, "code": "failed"}
    # a waiting design that asked for a character and got none gets its pose now
    out["designs_updated"] = len(slide_design.apply_approved_poses(client_id)) if req.verdict == "approved" else 0
    log_activity(client_id, "agent_characters", "poses_decided",
                 {"verdict": req.verdict, "count": len(out["changed"])}, {})
    return {"success": True, "data": {**out, **_avatars_data(client_id)}}

class PoseRequest(BaseModel):
    poses: list = []

class BusinessAvatarRequest(BaseModel):
    name: str = ""
    personality: str = ""
    look: str = ""

def _avatars_write(request: Request):
    """A write on the Avatars page is the client's own — never the admin's read-only view."""
    if _admin_view_client(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "ERR_READ_ONLY"})

def _avatars_data(client_id: int) -> dict:
    from core import agent_characters, business_avatars
    return {"team": agent_characters.client_team(client_id, _client_lang(client_id)),
            "request_max": agent_characters.MAX_REQUEST_POSES, "business": business_avatars.view(client_id)}

@app.post("/api/client/avatars/team/{agent}/poses")
def client_avatar_team_request(agent: str, req: PoseRequest, request: Request):
    # Plain `def`: the poses are generated inside this request (a thread after
    # the response only moves while a request is in flight — CLAUDE.md)
    client_id = _require_session(request)
    _avatars_write(request)
    from core import agent_characters
    try:
        out = agent_characters.client_request_poses(client_id, agent, [str(p) for p in req.poses])
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "pose_needed"})
    except Exception as e:
        print(f"[avatars] client {client_id}: pose request failed: {type(e).__name__}: {str(e)[:200]}")
        return {"success": False, "code": "failed"}
    log_activity(client_id, "agent_characters", "poses_requested",
                 {"agent": agent, "made": len(out["made"]), "failed": out["failed"]}, {})
    return {"success": True, "data": {**out, **_avatars_data(client_id)}}

@app.post("/api/client/avatars/business")
def client_business_avatar_create(req: BusinessAvatarRequest, request: Request):
    client_id = _require_session(request)
    _avatars_write(request)
    from core import business_avatars
    try:
        made = business_avatars.create(client_id, req.name, req.personality, req.look)
    except business_avatars.Refused as e:
        return {"success": False, "code": e.code}
    log_activity(client_id, "business_avatars", "avatar_created", {"avatar_id": made["avatar_id"]}, {})
    return {"success": True, "data": {"avatar_id": made["avatar_id"], **_avatars_data(client_id)}}

@app.post("/api/client/avatars/business/{avatar_id}/poses")
def client_business_avatar_poses(avatar_id: str, req: PoseRequest, request: Request):
    client_id = _require_session(request)
    _avatars_write(request)
    from core import business_avatars
    try:
        out = business_avatars.add_poses(client_id, avatar_id, [str(p) for p in req.poses])
    except business_avatars.Refused as e:
        return {"success": False, "code": e.code}
    except Exception as e:
        print(f"[avatars] client {client_id}: business pose request failed: {type(e).__name__}: {str(e)[:200]}")
        return {"success": False, "code": "failed"}
    return {"success": True, "data": {**out, **_avatars_data(client_id)}}

@app.post("/api/client/avatars/business/poses/decide")
def client_business_avatar_decide(req: PoseDecisionRequest, request: Request):
    client_id = _require_session(request)
    _avatars_write(request)
    from core import business_avatars
    if req.verdict not in business_avatars.VERDICTS or not req.pose_ids or len(req.pose_ids) > 500:
        raise HTTPException(status_code=400, detail={"code": "bad_decision"})
    out = business_avatars.decide(client_id, [str(p) for p in req.pose_ids], req.verdict)
    return {"success": True, "data": {**out, **_avatars_data(client_id)}}

@app.post("/api/client/avatars/business/{avatar_id}/delete")
def client_business_avatar_delete(avatar_id: str, request: Request):
    client_id = _require_session(request)
    _avatars_write(request)
    from core import business_avatars
    try:
        business_avatars.remove(client_id, avatar_id)
    except business_avatars.Refused as e:
        return {"success": False, "code": e.code}
    log_activity(client_id, "business_avatars", "avatar_removed", {"avatar_id": avatar_id}, {})
    return {"success": True, "data": _avatars_data(client_id)}

@app.get("/api/client/avatars/business/{avatar_id}/face")
def client_business_avatar_face(avatar_id: str, request: Request):
    client_id = _require_session(request)
    from core import business_avatars
    try:
        content = business_avatars.thumb(client_id, avatar_id=avatar_id)
    except Exception:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

@app.get("/api/client/avatars/business/pose/{pose_id}/thumb")
def client_business_avatar_pose_thumb(pose_id: str, request: Request):
    client_id = _require_session(request)
    from core import business_avatars
    try:
        content = business_avatars.thumb(client_id, pose_id=pose_id)
    except Exception:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

@app.post("/api/client/actions/{proposal_id}/decide")
def client_decide_action(proposal_id: int, req: ActionDecisionRequest, request: Request,
                         background_tasks: BackgroundTasks):
    # Plain `def`: an approved action may make blocking calls
    client_id = _require_session(request)
    from core import agent_actions
    staff = _admin_view_client(request) is not None
    if staff:
        # Staff in the client's dashboard: only an explicitly marked staff
        # action, audited BEFORE it runs (no audit → nothing runs)
        if not req.staff_action:
            raise HTTPException(status_code=403, detail={"code": "ERR_STAFF_ACTION_REQUIRED"})
        try:
            _admin_view_audit(request, "staff_action_requested", client_id,
                              f"proposal {proposal_id} {req.decision}")
        except admin_view.AuditUnavailable:
            raise HTTPException(status_code=503, detail={"code": "ERR_AUDIT_UNAVAILABLE"})
    result = agent_actions.decide(proposal_id, actor="client", actor_client_id=client_id,
                                  decision=req.decision, background_tasks=background_tasks, staff=staff,
                                  choice=req.choice)
    if staff:
        try:
            _admin_view_audit(request, "staff_action_result", client_id,
                              f"proposal {proposal_id} {req.decision}: "
                              f"{result.get('status') or result.get('code')}")
        except admin_view.AuditUnavailable:
            alert("admin_view", [f"client {client_id}: staff action on proposal {proposal_id} ran "
                                 f"but its result was not audited"])
    if not result.get("success"):
        raise HTTPException(status_code=result.get("http", 400), detail={"code": result.get("code")})
    return {"success": True, "data": result}

@app.get("/api/admin/control-room/{client_id}/actions")
def admin_open_actions(client_id: int, request: Request):
    _require_admin(request)
    from core import agent_actions
    return {"success": True, "data": agent_actions.open_cards(client_id, actor="admin")}

@app.post("/api/admin/control-room/{client_id}/actions/{proposal_id}/decide")
def admin_decide_action(client_id: int, proposal_id: int, req: ActionDecisionRequest,
                        request: Request, background_tasks: BackgroundTasks):
    _require_admin(request)
    from core import agent_actions
    result = agent_actions.decide(proposal_id, actor="admin", actor_client_id=client_id,
                                  decision=req.decision, background_tasks=background_tasks, choice=req.choice)
    if not result.get("success"):
        raise HTTPException(status_code=result.get("http", 400), detail={"code": result.get("code")})
    return {"success": True, "data": result}

@app.post("/api/admin/control-room/{client_id}/capability-check")
def admin_capability_check(client_id: int, request: Request):
    # Plain `def`: ~10 blocking chat turns. DRY RUN: nothing is stored, no
    # card is created, no alert is raised — it shows what the client's agents
    # would answer right now and flags any "can't see / go check" reply.
    _require_admin(request)
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    from core import agent_actions
    return {"success": True, "data": agent_actions.capability_check(client_id)}

# ─── PHP2Shell exposure (core/php_exposure, docs/INCIDENT-PHP2SHELL.md) ─────
# Admin only. The scan is ONE ordinary anonymous HEAD/GET of each known
# WordPress homepage, reading response headers — never a probe or payload.

@app.get("/api/admin/php-exposure")
def admin_php_exposure(request: Request):
    _require_admin(request)
    from core import php_exposure
    return {"success": True, "data": php_exposure.overview()}

@app.post("/api/admin/php-exposure/scan")
def admin_php_exposure_scan(request: Request, client_id: int = 0):
    # Plain `def`: one HTTP request (two at most) per known site
    _require_admin(request)
    from core import php_exposure
    return {"success": True, "data": php_exposure.run_scan(client_id or None)}

@app.get("/api/admin/site-updates/{client_id}")
def admin_site_updates(request: Request, client_id: int, refresh: bool = False):
    # Plain `def`: the site's REST lists + directory lookups. Status only —
    # updates run solely through the client's confirmation card (core/site_updates)
    _require_admin(request)
    from core import site_updates
    try:
        return {"success": True, "data": site_updates.status(client_id, refresh=refresh)}
    except Exception as e:
        return {"success": False, "error": f"site not readable: {type(e).__name__}"}

@app.get("/api/website/php-exposure-scan", dependencies=_admin_only)
def website_php_exposure_scan():
    # Scheduler twin of the admin button (X-Admin-Key), like /api/website/scan
    from core import php_exposure
    return {"success": True, "data": php_exposure.run_scan()}

class AdminProposeActionRequest(BaseModel):
    name: str

@app.post("/api/admin/control-room/{client_id}/actions/propose")
def admin_propose_action(client_id: int, req: AdminProposeActionRequest, request: Request):
    # A Control Room button that PROPOSES a no-param admin action (e.g.
    # rotate_wordpress_password from the PHP2Shell panel) — the same propose()
    # the admin chat uses, every guard included; it still runs only on the
    # card's approve click (decide).
    _require_admin(request)
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    from core import agent_actions, client_state
    result = agent_actions.propose(client_id, "admin_chat", "website", {"name": req.name, "params": {}},
                                   state=client_state.snapshot(client_id))
    if not result.get("card"):
        raise HTTPException(status_code=400, detail={"code": result.get("error") or "not_proposed"})
    return {"success": True, "data": result}

@app.post("/api/admin/control-room/feedback/{feedback_id}/reviewed")
def admin_control_room_feedback_reviewed(feedback_id: int, request: Request):
    # Browser-session twin of /api/admin/feedback/{id}/reviewed, which is
    # X-Admin-Key only - so until now no screen could mark feedback as read
    _require_admin(request)
    from agents.engagement_agent import mark_feedback_reviewed
    return {"success": True, "data": mark_feedback_reviewed(feedback_id)}

class AdminAgentChatRequest(BaseModel):
    persona: str = "general"
    message: str

@app.post("/api/admin/control-room/{client_id}/chat")
def admin_control_room_chat(client_id: int, req: AdminAgentChatRequest, request: Request):
    # Plain `def`: grounding makes several blocking reads, then one LLM call
    _require_admin(request)
    from core import control_room
    if not get_client(client_id):
        raise HTTPException(status_code=404, detail="Client not found")
    result = control_room.ask_agent(client_id, req.persona, req.message)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail={"code": result.get("code")})
    return {"success": True, "data": result}

@app.get("/api/budget/scan", dependencies=_admin_only)
def budget_scan():
    """Weekly cron (X-Admin-Key) - snapshots every active client's financial
    picture for trend history and raises deduped deviation alerts. See the
    budget skill for the scheduler command."""
    from agents.budget_agent import run_weekly_scan
    return {"success": True, "data": run_weekly_scan()}

@app.get("/api/admin/clients/{client_id}/seo/pending-strategy")
def admin_seo_pending_strategy(client_id: int, request: Request):
    """Admin dashboard drawer's SEO approval surface (session cookie, not
    X-Admin-Key — this is the browser-facing counterpart to the /api/seo/*
    server-to-server endpoints)."""
    _require_admin(request)
    from agents.seo_agent import get_pending_strategy
    return {"success": True, "data": get_pending_strategy(client_id)}

@app.post("/api/admin/clients/{client_id}/seo/approve-strategy")
def admin_seo_approve_strategy(client_id: int, request: Request):
    _require_admin(request)
    from agents.seo_agent import approve_strategy
    result = approve_strategy(client_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

# ─── Feature announcements — ADMIN authoring ─────────────────────────────────
# Johnny decides when something is ready to tell clients about; nothing here is
# created by a deploy. Targeting and persona come from core/feature_catalog.py,
# so this surface only carries the note and the live/draft switch.

@app.get("/api/admin/feature-announcements")
def admin_list_feature_announcements(request: Request):
    _require_admin(request)
    from core import feature_announcements, feature_catalog
    return {"success": True, "data": {
        "announcements": feature_announcements.list_announcements(),
        # The dropdown of what can be announced — the catalogue itself, so a new
        # feature becomes announceable with no change to this endpoint.
        "features": [{"key": f["key"], "name_he": f["name_he"], "persona": f["persona"],
                      "audience": "כל הלקוחות" if f["relevance"].get("always")
                                  else "לקוחות רלוונטיים בלבד"}
                     for f in feature_catalog.FEATURES],
        "table_ready": feature_announcements.table_ready(),
        "migration": "migrations/2026-08-08-feature-announcements.sql",
    }}

class FeatureAnnouncementCreate(BaseModel):
    feature_key: str
    title: str = ""
    note: str
    status: str = "draft"

@app.post("/api/admin/feature-announcements")
def admin_create_feature_announcement(req: FeatureAnnouncementCreate, request: Request):
    _require_admin(request)
    from core import feature_announcements
    result = feature_announcements.create_announcement(
        req.feature_key, req.title, req.note, req.status)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return result

class FeatureAnnouncementStatus(BaseModel):
    status: str   # draft | live | archived

@app.patch("/api/admin/feature-announcements/{announcement_id}")
def admin_set_feature_announcement_status(announcement_id: int,
                                          req: FeatureAnnouncementStatus, request: Request):
    _require_admin(request)
    from core import feature_announcements
    result = feature_announcements.set_status(announcement_id, req.status)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return result

@app.delete("/api/admin/feature-announcements/{announcement_id}")
def admin_delete_feature_announcement(announcement_id: int, request: Request):
    _require_admin(request)
    from core import feature_announcements
    result = feature_announcements.delete_announcement(announcement_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return result

# ─── Marketing automation (ManyChat) — ADMIN ONLY ────────────────────────────
# The credentials the CLIENT created and handed to Johnny, so he can sign in and
# build their automation. Deliberately admin-session only and deliberately NOT
# mirrored on any client endpoint: unlike every other integration there is no
# client-facing connect flow here, and the client must never be able to read
# back a stored password. See core/automation_service.py's module docstring.

@app.get("/api/admin/clients/{client_id}/automation")
def admin_automation_credentials(client_id: int, request: Request):
    _require_admin(request)
    from core import automation_service
    return {"success": True, "data": automation_service.get_credentials(client_id)}

class AutomationTokenRequest(BaseModel):
    vendor: str      # manychat (automation_service.VENDORS)
    api_token: str   # encrypted per client; passwords are no longer accepted

@app.get("/api/admin/costs/by-client-month")
def admin_costs_by_client_month(request: Request, months: int = 6):
    # OUR cost per client per month, by metering category (core/cost_tracker)
    _require_admin(request)
    from core.cost_tracker import costs_by_client_month
    return {"success": True, "data": costs_by_client_month(max(1, min(int(months), 24)))}

@app.get("/api/admin/automation/legacy-logins")
def admin_automation_legacy_logins(request: Request):
    # Clients still on a stored username/password (kept, never shown) — to be
    # moved to an API token
    _require_admin(request)
    from core import automation_service
    return {"success": True, "data": automation_service.legacy_logins()}

@app.post("/api/admin/clients/{client_id}/automation")
def admin_save_automation_credentials(client_id: int, req: AutomationTokenRequest, request: Request):
    _require_admin(request)
    from core import automation_service
    result = automation_service.save_token(client_id, req.vendor, req.api_token)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.delete("/api/admin/clients/{client_id}/automation/{vendor}")
def admin_delete_automation_credentials(client_id: int, vendor: str, request: Request):
    _require_admin(request)
    from core import automation_service
    result = automation_service.remove_credentials(client_id, vendor)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("errors", ["unknown error"]))
    return {"success": True, "data": result}

@app.get("/api/pricing/monitor-scan", dependencies=_admin_only)
def pricing_monitor_scan():
    """Bi-monthly cron (X-Admin-Key) - re-checks every vendor in
    core/third_party_pricing.py against its live pricing page and alerts on
    anything that isn't a confident match. See the price-monitoring skill
    for the scheduler command."""
    from agents.price_monitor_agent import run_price_check
    return {"success": True, "data": run_price_check()}

@app.get("/api/admin/alerts")
def admin_alerts(request: Request, status: str = None):
    _require_admin(request)
    return {"success": True, "data": admin_service.list_alerts(status)}

class BulkResolveRequest(BaseModel):
    ids: list[int]

# Takes the ids the admin was SHOWN, never a scope like "all open for client
# X": a scope would also close alerts that arrived after the screen rendered.
@app.post("/api/admin/alerts/resolve-bulk")
def admin_resolve_alerts_bulk(req: BulkResolveRequest, request: Request):
    _require_admin(request)
    if len(req.ids) > admin_service.BULK_RESOLVE_MAX:
        raise HTTPException(status_code=400, detail={"code": "ERR_TOO_MANY_IDS",
                                                     "max": admin_service.BULK_RESOLVE_MAX})
    return {"success": True, "data": admin_service.resolve_alerts(req.ids)}

@app.post("/api/admin/alerts/{alert_id}/resolve")
def admin_resolve_alert(alert_id: int, request: Request):
    _require_admin(request)
    return {"success": True, "data": admin_service.resolve_alert(alert_id)}

@app.get("/api/admin/reports")
def admin_reports(request: Request):
    _require_admin(request)
    return {"success": True, "data": admin_service.list_weekly_reports()}

@app.get("/api/admin/settings")
def admin_get_settings(request: Request):
    _require_admin(request)
    return {"success": True, "data": admin_service.get_settings()}

@app.put("/api/admin/settings")
def admin_update_settings(request: Request, changes: dict):
    _require_admin(request)
    return {"success": True, "data": admin_service.update_settings(changes)}

@app.get("/api/admin/pricing")
def admin_pricing_reference(request: Request):
    """Read-only unified pricing reference (setup fees, platform management,
    organic SEO tiers, website hosting, avatar tier, and client-direct
    external cost references) - pulled live from PRICING/budget_agent,
    never a second copy of any number. See admin_service.get_pricing_reference."""
    _require_admin(request)
    return {"success": True, "data": admin_service.get_pricing_reference()}

@app.get("/health")
async def health():
    return {"status": "ok", "service": "uallak-super-system"}

# ─── Page-driven warm-up (core/warmup, docs/WARMUP.md) ───────────────────────
# Public on purpose (the login page's next stop must already be warm) and
# touches NOTHING: no Supabase, no Drive, no model. Rate-limited per IP in memory.
_WARMUP_HEADERS = {"Cache-Control": "no-store"}

@app.get("/api/warmup/")
async def warmup_ping(request: Request):
    from core import warmup
    if not warmup.allow(_request_ip(request)):
        return JSONResponse({"ok": False}, status_code=429, headers=_WARMUP_HEADERS)
    return JSONResponse(warmup.ping(), headers=_WARMUP_HEADERS)

@app.get("/api/warmup/config")
def warmup_config(request: Request):
    # Once per page load: the ping interval (admin setting, 60 s cache)
    from core import warmup
    if not warmup.allow(_request_ip(request)):
        return JSONResponse({"ok": False}, status_code=429, headers=_WARMUP_HEADERS)
    return JSONResponse({"ok": True, "interval_seconds": warmup.interval_seconds(), "version": warmup.version()},
                        headers=_WARMUP_HEADERS)

class DynamicQRequest(BaseModel):
    intro: str
    answers: dict
    lead_id: str = ""   # cost attribution (core/cost_tracker)

@app.post("/api/dynamic-questions")
def dynamic_questions(req: DynamicQRequest):
    try:
        from agents.onboarding_agent import get_dynamic_questions, get_api_key
        api_key = os.environ.get("ANTHROPIC_API_KEY", "") or get_api_key()
        with _sales_cost_owner(req.lead_id):
            questions = get_dynamic_questions(req.intro, req.answers, api_key)
        return {"questions": questions}
    except Exception as e:
        return {"questions": []}

class FilterRequest(BaseModel):
    intro: str
    answers: dict
    lead_id: str = ""   # cost attribution (core/cost_tracker)

@app.post("/api/filter-questions")
def filter_questions_endpoint(req: FilterRequest):
    try:
        from agents.question_filter import get_skip_ids
        with _sales_cost_owner(req.lead_id):
            return {"skip_ids": get_skip_ids(req.intro)}
    except Exception as e:
        import traceback
        print(f"Filter error: {e}")
        traceback.print_exc()
        return {"skip_ids": []}

# TikTok domain verification (signature-file method) — must resolve at the
# site root exactly, so it's registered as a route BEFORE the root catch-all
# mount below (routes beat mounts, but keep the visual ordering honest too).
# Needed for TikTok developer-app URL-ownership verification; harmless to
# keep serving permanently.
@app.get("/tiktokrJGb1d7R9INmQdVAEt5me4e6LEOQtAXk.txt", include_in_schema=False)
async def tiktok_domain_verification():
    return PlainTextResponse("tiktok-developers-site-verification=rJGb1d7R9INmQdVAEt5me4e6LEOQtAXk")

# ─── Landing pages: the PUBLIC serving routes ────────────────────────────────
# ONE shared route serves every client's landing pages — no per-client or
# per-page hosting project, which is the whole reason this scales past the
# ~30-project ceiling that shaped the hosting decision. Registered here, before
# the root catch-all mount, for the same reason as the TikTok file above.

@app.get("/_uallak-verify", include_in_schema=False)
def landing_domain_verify_marker():
    # Answers on EVERY hostname that reaches this app, which is exactly what
    # makes it a proof of routing: core/landing_domains.verify_domain fetches
    # this over HTTPS on the client's own hostname. It carries no secret and
    # identifies no client — it only proves "this hostname reaches uallak".
    from core.landing_domains import VERIFY_BODY
    return PlainTextResponse(VERIFY_BODY)

def _lp_client(client_segment: str) -> int:
    # The client id is the trailing numeric segment of the slug (see
    # landing_pages.client_slug) — no lookup table, and a renamed business
    # keeps working.
    match = re.search(r"(\d+)$", client_segment or "")
    if not match:
        raise HTTPException(status_code=404, detail="not found")
    return int(match.group(1))


def _lp_live_page(client_id: int, page_slug: str) -> dict:
    from core import landing_pages
    try:
        page = landing_pages.get_by_slug(client_id, page_slug)
    except Exception as e:
        print(f"[landing] lookup failed for client {client_id}/{page_slug}: {type(e).__name__}")
        raise HTTPException(status_code=503, detail="temporarily unavailable")
    # A draft (or a page taken down) is not publicly reachable — same 404 as a
    # page that never existed, so an unpublished slug can't be probed for.
    if not page or page.get("status") != "published":
        raise HTTPException(status_code=404, detail="not found")
    return page


def _lp_business(client_id: int) -> str:
    try:
        from agents.client_agent import get_client
        return (get_client(client_id) or {}).get("business_name", "") or ""
    except Exception:
        return ""


def _lp_links(slug: str, contact: dict, base: str = "") -> dict:
    # ABSOLUTE paths (2026-11-07): a relative "<slug>/go/call" broke on a URL
    # with a trailing slash, and a designed page's script reads the href.
    # `base`: "/lp/<client>" on the shared host, "" on the client's own
    # domain (where /<slug> is the page). The counting redirects need nothing
    # else: the target is read from the live version on the server.
    links = {"privacy": f"{base}/privacy", "terms": f"{base}/terms"}
    for kind, key in (("call", "phone"), ("whatsapp", "whatsapp"), ("store", "store_url")):
        if contact.get(key):
            links[kind] = f"{base}/{slug}/go/{kind}"
    return links


def _lp_preview_links(client_segment: str, slug: str, visible: dict) -> dict:
    # The preview's buttons go STRAIGHT to the real destination (tel: /
    # wa.me with its text / the store) — not counted, and a draft has no
    # public /go/ route. Before 2026-11-07 they were "#" (the dead buttons).
    from core import landing_pages
    links = _lp_links(slug, visible["contact"], base=f"/lp/{client_segment}")
    for kind in ("call", "whatsapp", "store"):
        if kind in links:
            links[kind] = landing_pages.button_target(visible["contact"], kind, title=visible.get("title", ""))
    return links


def _lp_host_of(request: Request) -> str:
    from core import landing_tracking
    lp_host = request.headers.get(landing_tracking.LP_HOST_HEADER, "")
    if request.url.path.startswith("/lp-host/") and lp_host:
        return lp_host.strip().lower()
    return ""


def _lp_legal(client_segment: str, kind: str, request: Request = None):
    from core import landing_pages
    client_id = _lp_client(client_segment)
    try:
        if not landing_pages.count_active(client_id):
            raise HTTPException(status_code=404, detail="not found")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="temporarily unavailable")
    hosts = [_lp_host_of(request)] if request is not None else []
    return HTMLResponse(landing_pages.render_legal(kind, _lp_business(client_id)),
                        headers=landing_pages.page_headers(hosts))


@app.get("/lp/{client_segment}/privacy", include_in_schema=False)
def serve_landing_privacy(client_segment: str, request: Request):
    return _lp_legal(client_segment, "privacy", request)


@app.get("/lp/{client_segment}/terms", include_in_schema=False)
def serve_landing_terms(client_segment: str, request: Request):
    return _lp_legal(client_segment, "terms", request)


@app.get("/lp/{client_segment}/{page_slug}/go/{kind}", include_in_schema=False)
def landing_go(client_segment: str, page_slug: str, kind: str, background_tasks: BackgroundTasks,
               text: str = ""):
    # The call / WhatsApp / store buttons: count the click (our own counter,
    # every hostname), then hand the visitor on. The NUMBER / URL comes ONLY
    # from the live version's validated contact — never from the request.
    # `text` (WhatsApp only) is the prefilled message the page built from
    # the visitor's choices: forwarded to wa.me as ?text=, sanitized and
    # clipped; without it, a default line naming the page.
    from core import landing_pages, landing_tracking
    if kind not in ("call", "whatsapp", "store"):
        raise HTTPException(status_code=404, detail="not found")
    client_id = _lp_client(client_segment)
    page = _lp_live_page(client_id, page_slug)
    live = landing_pages.visible_of(client_id, page)
    target = landing_pages.button_target(live["contact"], kind, text=text, title=live.get("title", ""))
    if not target:
        raise HTTPException(status_code=404, detail="not found")
    background_tasks.add_task(landing_tracking.bump, page["id"], client_id,
                              {"call": "calls", "whatsapp": "whatsapp", "store": "store"}[kind])
    return RedirectResponse(url=target, status_code=302)


_LP_MEDIA_NAME = re.compile(r"^(\d{1,12})-([0-9a-f]{12})\.webp$")

@app.get("/lp-media/{client_id}/{name}", include_in_schema=False)
def serve_landing_image(client_id: int, name: str):
    # A landing page's photo: OUR stored copy (core/landing_images), never
    # Drive. Public like the page itself; the row must match client AND id AND
    # key, so ids can't be walked across clients. Immutable: a changed photo
    # is a new row with a new key.
    from core import landing_images
    match = _LP_MEDIA_NAME.match(name or "")
    if not match:
        raise HTTPException(status_code=404, detail="not found")
    try:
        row = landing_images.get_image(client_id, int(match.group(1)), match.group(2))
    except Exception:
        raise HTTPException(status_code=503, detail="temporarily unavailable")
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    import base64 as _b64
    return Response(content=_b64.b64decode(row["data_b64"]), media_type="image/webp",
                    headers={"Cache-Control": "public, max-age=31536000, immutable",
                             "X-Content-Type-Options": "nosniff"})


@app.get("/lp/{client_segment}/{page_slug}", include_in_schema=False)
def serve_landing_page(client_segment: str, page_slug: str, request: Request,
                       background_tasks: BackgroundTasks):
    # PUBLIC and unauthenticated by necessity — this is the page a real visitor
    # loads. Plain `def`: Supabase reads are blocking.
    from core import landing_pages, landing_tracking
    from core.session import create_lead_capture_token

    client_id = _lp_client(client_segment)
    page = _lp_live_page(client_id, page_slug)
    visible = landing_pages.visible_of(client_id, page)   # the LIVE version, not the newest draft

    base = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com").rstrip("/")
    capture_url = f"{base}/api/leads/capture/{create_lead_capture_token(client_id)}"
    # The redirect target is THIS request's own URL, so it always matches the
    # host the visitor actually used — the shared URL or the client's own
    # domain. That is what satisfies the capture endpoint's same-host-https
    # open-redirect guard in both states, without this route having to know
    # which one it is serving.
    public_url = str(request.url.replace(query="", scheme="https")).rstrip("/")
    lp_host = _lp_host_of(request)
    links_base = f"/lp/{client_segment}"
    if lp_host:
        # Through the Worker: the visitor is on THEIR host, so the thank-you
        # redirect must be too, and the buttons are /<slug>/go/… there
        public_url = f"https://{lp_host}/{page['slug']}"
        links_base = ""
    # Tag Manager only through the client's own verified hostname (our Worker
    # sets the header) — never on app.uallak.com, which carries the sessions.
    gtm = landing_tracking.gtm_container(client_id, request.headers.get(landing_tracking.LP_HOST_HEADER, ""))
    # Attribution rides in as hidden fields rendered from THIS request's query
    # string — no JS on the page, and it still works with JS disabled.
    page_html = landing_pages.render_page(
        page, capture_url, public_url,
        sent=request.query_params.get("sent") == "1",
        query_params=request.query_params,
        path=request.url.path,
        referrer=request.headers.get("referer", ""),
        visible=visible, business_name=_lp_business(client_id),
        links=_lp_links(page["slug"], visible["contact"], base=links_base),
        gtm_container=gtm, form_stamp=landing_tracking.make_stamp(client_id))
    if request.query_params.get("sent") != "1":
        background_tasks.add_task(landing_tracking.bump, page["id"], client_id, "views",
                                  len(page_html.encode("utf-8")))
    # THE rail: the CSP sandbox, on every page response (landing_pages.page_csp)
    return HTMLResponse(page_html, headers=landing_pages.page_headers([lp_host], gtm=bool(gtm)))


# The client's OWN domain (lp.theirbusiness.co.il → Cloudflare for SaaS → our
# Worker, docs/LANDING_PAGES.md §1): the Worker forwards <their-host>/<path> to
# /lp-host/<path> with the visitor's hostname in x-uallak-lp-host. The
# hostname picks the client — only a VERIFIED one — and the same handlers
# serve. A forged header only shows that client's public page to whoever
# forged it.
def _lp_host_segment(request: Request) -> str:
    from core import landing_domains, landing_tracking
    try:
        client_id = landing_domains.client_for_hostname(request.headers.get(landing_tracking.LP_HOST_HEADER, ""))
    except Exception:
        raise HTTPException(status_code=503, detail="temporarily unavailable")
    if not client_id:
        raise HTTPException(status_code=404, detail="not found")
    return f"c{client_id}"


@app.get("/lp-host/privacy", include_in_schema=False)
def serve_host_privacy(request: Request):
    return _lp_legal(_lp_host_segment(request), "privacy", request)


@app.get("/lp-host/terms", include_in_schema=False)
def serve_host_terms(request: Request):
    return _lp_legal(_lp_host_segment(request), "terms", request)


@app.get("/lp-host/{page_slug}/go/{kind}", include_in_schema=False)
def serve_host_go(page_slug: str, kind: str, request: Request, background_tasks: BackgroundTasks,
                  text: str = ""):
    return landing_go(_lp_host_segment(request), page_slug, kind, background_tasks, text)


@app.get("/lp-host/{page_slug}", include_in_schema=False)
def serve_host_page(page_slug: str, request: Request, background_tasks: BackgroundTasks):
    return serve_landing_page(_lp_host_segment(request), page_slug, request, background_tasks)

# ─── The public homepage (reviewed by Google and TikTok) ─────────────────────
# ONE static handler serves it, exactly as before. The route below exists only
# for the v2 look (core/homepage_v2, docs/HOMEPAGE-V2.md): with the admin
# setting homepage_v2_enabled OFF (the default) it hands the request to that
# same handler and the same file — byte-for-byte today's page. ON (or the
# owner's own preview, /?home=v2) = the same HTML with two tags added.
# (_landing_static is the same handler class on the same folder as the root
# mount at the bottom of this file, which still serves every other path.)
_landing_static = StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "landing"), html=True)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def homepage(request: Request):
    from core import homepage_v2
    try:
        v2 = homepage_v2.wants_preview(request.query_params.get(homepage_v2.PREVIEW_PARAM)) or homepage_v2.enabled()
        if v2:
            # no-store: switching the setting off must show the old page at once
            return HTMLResponse(homepage_v2.page() if request.method == "GET" else "",
                                headers={"Cache-Control": "no-store"})
    except Exception as e:
        print(f"[homepage_v2] falling back to the current page ({type(e).__name__})")
    try:
        return await _landing_static.get_response("index.html", request.scope)
    except Exception as e:
        # Belt and braces for the one page the platforms review: the same
        # file, sent directly. The homepage never answers with an error
        # because of this route.
        print(f"[homepage_v2] static handler failed ({type(e).__name__}) — sending the file directly")
        from fastapi.responses import FileResponse
        return FileResponse(os.path.join(BASE_DIR, "dashboard", "landing", "index.html"), media_type="text/html")

# Must be last — catch-all for the landing page
app.mount("/", StaticFiles(directory=os.path.join(BASE_DIR, "dashboard", "landing"), html=True), name="landing")
