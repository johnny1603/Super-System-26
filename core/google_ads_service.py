"""Low-level Google Ads plumbing: OAuth2 consent/token flow + REST API calls.

Auth model (deliberate — see .claude/skills/google-ads/SKILL.md):
- Each client authorizes THEIR OWN Google Ads account via OAuth2 ("Connect Now"
  in the dashboard). We store the per-client refresh token in client_accounts.
- Service accounts are NOT used: the Google Ads API only accepts them through
  Workspace domain-wide delegation, which doesn't fit standalone client accounts.
- The OAuth client (GOOGLE_OAUTH_CLIENT_ID/SECRET) is ours; the refresh token
  is the client's. Both go on every API call.
- NO DEVELOPER TOKEN IS REQUIRED BY THIS CODE. GOOGLE_ADS_DEVELOPER_TOKEN is
  sent when it happens to be set and is never a condition: a missing token
  must not stop a call or turn a client's page into "not connected".
- NOTHING HERE STATES WHAT GOOGLE ALLOWS THE PROJECT. No access level is
  named in this code base (core/google_ads_quota says why). Whether a call
  is permitted is learned by making it: a refusal is raised with Google's
  own message.

Business logic lives in agents/google_ads_agent.py — this module only talks HTTP.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx

from agents.keys_agent import get_key
from core import google_ads_quota

# Bump in one place when Google sunsets this version. Google moved to MONTHLY
# releases in January 2026, so a major version now lives ~6 months, not ~a year
# - this needs checking a few times a year, not annually.
#   v21 sunset 2026-08-05 (this constant sat on it for 13 days, silently
#   breaking every Google Ads call - see AdsApiVersionSunsetError below, which
#   exists so that can never be a quiet failure again)
#   v22 sunsets 2026-10; v23 ~2027-02; v24 ~2027-05; v25 is current.
# Always jump to the NEWEST version, not the next one up - it resets the clock.
ADS_API_VERSION = "v25"
ADS_BASE_URL = f"https://googleads.googleapis.com/{ADS_API_VERSION}"
OAUTH_CONSENT_URL = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
OAUTH_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
# What Google Ads NEEDS (adwords, the API's only OAuth scope) — a slice of
# THE one list, core/google_scopes.GOOGLE_SCOPES, which is what the consent
# actually requests (all six, one screen; docs/GOOGLE-SCOPES.md).
from core import google_scopes  # noqa: E402
ADS_SCOPES = google_scopes.ADS_SCOPES
PUBLIC_APP_URL = os.environ.get("PUBLIC_APP_URL", "https://app.uallak.com")
REDIRECT_PATH = "/api/oauth/google-ads/callback"
TIMEOUT = 20

# The daily operations ceiling lives in ONE place: core/google_ads_quota
# (OPERATIONS_PER_DAY, our own guard). Counted there, shown on
# /admin/connections/, the owner alerted at half.

# refresh_token -> (access_token, expires_at_epoch). Access tokens live ~1h;
# in-memory cache is fine (rule 7: no local-file state, memory is allowed).
_access_token_cache = {}


def _count_operation(operations: int = 1):
    """Count before the call goes out; google_ads_quota.QuotaExceeded (by name,
    with the day's figures) when it does not fit. A get / search is 1; a
    mutate is one per operation inside it."""
    google_ads_quota.spend(operations)


def redirect_uri() -> str:
    return f"{PUBLIC_APP_URL}{REDIRECT_PATH}"


def build_consent_url(state: str) -> str:
    """URL for Google's OAuth consent screen: THE six scopes on one screen
    (core/google_scopes.consent_url). access_type=offline + prompt=consent
    are required to get a refresh token every time (without prompt=consent
    Google only returns one on the very first authorization)."""
    return google_scopes.consent_url(redirect_uri(), state)


def exchange_code(code: str, redirect_uri_override: str = None) -> dict:
    """Authorization code -> {access_token, refresh_token, expires_in, ...}.

    SHARED by every Google consent on our one OAuth client (GTM and YouTube
    reuse it). Google requires the redirect_uri here to be
    IDENTICAL to the one the consent URL used — so a caller whose consent
    went to its own callback MUST pass that callback. Before 2026-10-13 this
    always sent the Google Ads callback, and every non-Ads consent failed the
    exchange with 400 redirect_uri_mismatch. Defaults to Google Ads' own."""
    response = httpx.post(
        OAUTH_TOKEN_URL,
        data={
            "client_id": get_key("GOOGLE_OAUTH_CLIENT_ID"),
            "client_secret": get_key("GOOGLE_OAUTH_CLIENT_SECRET"),
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri_override or redirect_uri(),
        },
        timeout=TIMEOUT,
    )
    if response.status_code >= 400:
        # Google's error body names the cause ("redirect_uri_mismatch",
        # "invalid_grant", ...) and carries no secret; raise_for_status alone
        # drops it, which is how the redirect_uri bug went undiagnosed.
        print(f"[google oauth] token exchange failed: HTTP {response.status_code} "
              f"redirect_uri={redirect_uri_override or redirect_uri()} body={response.text[:500]}")
    response.raise_for_status()
    return response.json()


def revoke_token(refresh_token: str) -> bool:
    """Revoke the client's OAuth grant at Google, so our stored refresh token
    stops working even if a copy survives somewhere. Google returns 200 on
    success and 400 for an already-invalid/revoked token — both mean the grant
    is dead, so both count as success. Never raises: disconnect flows must not
    fail because the token was already dead."""
    try:
        response = httpx.post(
            OAUTH_REVOKE_URL,
            data={"token": refresh_token},
            timeout=TIMEOUT,
        )
        _access_token_cache.pop(refresh_token, None)
        if response.status_code in (200, 400):
            return True
        print(f"[google_ads_service] token revoke returned {response.status_code}: {response.text[:200]}")
        return False
    except Exception as e:
        print(f"[google_ads_service] token revoke failed: {e}")
        return False


class GrantRevoked(httpx.HTTPStatusError):
    """The client's refresh token is dead — revoked, expired, or issued to
    another OAuth client. Only a new consent fixes it (core/google_ads_health).
    Carries Google's error CODE only: never the token, never the body. Still
    an HTTPStatusError, so every existing `except` keeps working."""

    def __init__(self, google_reason: str, response):
        super().__init__(f"Google Ads access revoked or expired ({google_reason})",
                         request=response.request, response=response)
        self.google_reason = google_reason
        self.status = response.status_code
        self.api = "oauth2.googleapis.com/token"


def _oauth_error_body(response):
    try:
        return response.json()
    except Exception:
        return None


def _access_token(refresh_token: str) -> str:
    cached = _access_token_cache.get(refresh_token)
    if cached and cached[1] > time.time():
        return cached[0]

    response = httpx.post(
        OAUTH_TOKEN_URL,
        data={
            "client_id": get_key("GOOGLE_OAUTH_CLIENT_ID"),
            "client_secret": get_key("GOOGLE_OAUTH_CLIENT_SECRET"),
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=TIMEOUT,
    )
    if response.status_code >= 400:
        from core.google_ads_health import dead_reason
        body = _oauth_error_body(response)
        reason = dead_reason(response.status_code, body)
        if reason:
            _access_token_cache.pop(refresh_token, None)
            raise GrantRevoked(reason, response)
        # The error CODE only (e.g. invalid_client = OUR OAuth client config)
        code = str((body or {}).get("error") or "") if isinstance(body, dict) else ""
        print(f"[google_ads_service] token refresh failed: HTTP {response.status_code} "
              f"error={code[:60] or 'unknown'}")
    response.raise_for_status()
    data = response.json()
    # 60s safety margin so we never send a token that expires mid-request
    _access_token_cache[refresh_token] = (data["access_token"], time.time() + data.get("expires_in", 3600) - 60)
    return data["access_token"]


def _headers(refresh_token: str) -> dict:
    headers = {
        "Authorization": f"Bearer {_access_token(refresh_token)}",
        "Content-Type": "application/json",
    }
    # Optional: sent when configured, NEVER required - see the module header
    developer_token = os.environ.get("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip()
    if developer_token:
        headers["developer-token"] = developer_token
    # Only needed when the authorized user reaches the account through an MCC
    # (manager) account - harmless to omit for directly-owned accounts
    login_customer_id = os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID", "")
    if login_customer_id:
        headers["login-customer-id"] = login_customer_id.replace("-", "")
    return headers


class AdsApiVersionSunsetError(RuntimeError):
    """ADS_API_VERSION points at a version Google no longer serves.

    This is a PLATFORM-WIDE outage, not one client's auth problem: every Google
    Ads call fails identically until the constant is bumped. It gets its own
    exception type because the v21 sunset (2026-08-05) was invisible for 13 days
    - each call site reported it as that client's failure, so nothing looked
    like "the integration is down". Callers should say so loudly and must never
    present it to a client as their problem.
    """


def _ads_error_message(response: httpx.Response) -> str:
    """Google Ads REST errors carry the useful message nested in JSON - surface
    it instead of a bare status code."""
    try:
        err = response.json().get("error", {})
        details = err.get("details", [{}])[0].get("errors", [{}])[0].get("message", "")
        return f"{response.status_code} {err.get('status', '')}: {details or err.get('message', '')}"
    except Exception:
        return f"{response.status_code}: {response.text[:300]}"


def _is_version_sunset(response: httpx.Response, message: str) -> bool:
    """Google sunsets a version in TWO phases and this has to catch both, since
    the first phase is what you hit on sunset day and the second is what you hit
    weeks later (both observed on v21):
      1. blocked  - HTTP 400, "Version vNN is deprecated. Requests to this
                    version will be blocked."
      2. removed  - the path itself stops existing: HTTP 404 with an EMPTY body
                    (no Ads error envelope, because nothing routed the request).
    A live version behaves differently on both counts - a genuine auth failure
    is 401 WITH the error envelope - so neither branch fires on a real
    client-side error. Both branches mean ADS_API_VERSION is what's wrong."""
    if "deprecated" in (message or "").lower():
        return True
    return response.status_code == 404 and '"error"' not in (response.text or "")


def _check(response: httpx.Response, what: str) -> dict:
    """Shared non-200 handling for every Ads call: raise the version-sunset
    error when the version is the problem, otherwise a normal RuntimeError
    carrying Google's own message. Returns the parsed body on success."""
    if response.status_code != 200:
        message = _ads_error_message(response)
        if _is_version_sunset(response, message):
            raise AdsApiVersionSunsetError(
                f"Google Ads API {ADS_API_VERSION} is no longer served by Google - "
                f"EVERY Google Ads call is failing until ADS_API_VERSION in "
                f"core/google_ads_service.py is bumped to the current version. "
                f"Google said: {message}"
            )
        raise RuntimeError(f"{what} failed - {message}")
    return response.json()


def list_accessible_customers(refresh_token: str) -> list:
    """Customer IDs (as plain digit strings) the authorizing user can access."""
    _count_operation()
    response = httpx.get(
        f"{ADS_BASE_URL}/customers:listAccessibleCustomers",
        headers=_headers(refresh_token),
        timeout=TIMEOUT,
    )
    resource_names = _check(response, "listAccessibleCustomers").get("resourceNames", [])
    return [name.split("/")[-1] for name in resource_names]


# listAccessibleCustomers returns EVERY account the login can reach — enabled,
# suspended, cancelled, never-finished setups and manager (MCC) accounts alike,
# in no meaningful order. Picking one needs each account's own facts first.
DESCRIBE_MAX_ACCOUNTS = 20
_DESCRIBE_GAQL = ("SELECT customer.id, customer.descriptive_name, customer.status, "
                  "customer.manager, customer.currency_code FROM customer")


def format_customer_id(customer_id: str) -> str:
    """1234567890 -> 123-456-7890, the way Google Ads itself shows it."""
    digits = "".join(ch for ch in str(customer_id or "") if ch.isdigit())
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}" if len(digits) == 10 else digits


def describe_customers(refresh_token: str, customer_ids: list) -> list:
    """Name, status and manager flag for each accessible account — one GAQL
    operation per account (capped at DESCRIBE_MAX_ACCOUNTS). An account Google
    refuses to query (not yet enabled, cancelled, suspended, or outside the
    login-customer-id's reach) comes back with status NOT_ENABLED /
    UNREADABLE instead of raising, so one dead account never hides the
    others. A version sunset still raises: that is an outage, not an answer."""
    accounts = []
    for customer_id in list(customer_ids)[:DESCRIBE_MAX_ACCOUNTS]:
        try:
            rows = search(refresh_token, customer_id, _DESCRIBE_GAQL)
            customer = (rows[0] if rows else {}).get("customer", {})
            accounts.append({
                "id": str(customer_id),
                "name": customer.get("descriptiveName", ""),
                "status": customer.get("status", "UNKNOWN"),
                "manager": bool(customer.get("manager")),
                "currency": customer.get("currencyCode", ""),
            })
        except AdsApiVersionSunsetError:
            raise
        except Exception as e:
            message = str(e)
            not_enabled = ("not yet enabled" in message or "deactivated" in message
                           or "CUSTOMER_NOT_ENABLED" in message)
            accounts.append({"id": str(customer_id), "name": "", "manager": False, "currency": "",
                             "status": "NOT_ENABLED" if not_enabled else "UNREADABLE",
                             "error": message[:200]})
    return accounts


def search(refresh_token: str, customer_id: str, gaql: str) -> list:
    """Run a GAQL query, return the raw result rows. Single page (10k rows) —
    plenty for per-client campaign reporting."""
    _count_operation()
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/googleAds:search",
        headers=_headers(refresh_token),
        json={"query": gaql},
        timeout=TIMEOUT,
    )
    return _check(response, "GAQL search").get("results", [])


HEBREW = "languageConstants/1027"
ISRAEL = "geoTargetConstants/2376"
KEYWORD_IDEAS_MAX = 20


# ─── Every Keyword Planner call is dated, described and logged (2026-12-02) ──
# A refusal could not be dated: 48-72 hours of logs held no line for
# generateKeywordIdeas or PERMISSION_DENIED, and the admin page showed a stored
# answer where a live one was expected. So each call, success or failure,
# leaves ONE log line and one record with the same four facts: when it was
# made, whether a developer-token header went with it (yes / no, never the
# value), the project number the OAuth credentials belong to, and Google's
# exact words.

_planner_local = threading.local()


def call_facts() -> dict:
    """What a Google Ads call of this process carries. No secret and no value
    of one: the project number is the public prefix of the OAuth client id
    (it is in every consent URL)."""
    try:
        prefix = str(get_key("GOOGLE_OAUTH_CLIENT_ID") or "").split("-")[0]
    except Exception:
        prefix = ""
    return {"developer_token_header_sent": bool(os.environ.get("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip()),
            "oauth_project_number": prefix if prefix.isdigit() else "unknown"}


def last_planner_call() -> dict:
    """The Keyword Planner call THIS thread made last: {"method", "called_at"
    (UTC), "ok", "google_said", "developer_token_header_sent",
    "oauth_project_number"}; {} when it made none."""
    return dict(getattr(_planner_local, "call", None) or {})


def _planner_call(method: str, refresh_token: str, customer_id: str, body: dict) -> dict:
    """ONE Keyword Planner request. Counted before it goes out (our own guard
    may refuse it: then nothing is sent and nothing is logged as a call).
    Returns the parsed body; a refusal is raised with Google's own message."""
    _planner_local.call = {}
    _count_operation()
    call = {"method": method, "called_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": False,
            "google_said": "", **call_facts()}
    try:
        response = httpx.post(f"{ADS_BASE_URL}/customers/{customer_id}:{method}", headers=_headers(refresh_token),
                              json=body, timeout=TIMEOUT)
        if response.status_code == 200:
            data = response.json()
            call.update(ok=True, google_said=f"200 OK, {len(data.get('results') or [])} result(s)")
            return data
        call["google_said"] = _ads_error_message(response)
        return _check(response, method)
    except Exception as e:
        if not call["google_said"]:
            # the call did not complete (network, timeout, token refresh): said as that, never as an answer of Google's
            call["google_said"] = f"no answer from Google: {type(e).__name__}: {str(e)[:300]}"
        raise
    finally:
        _planner_local.call = call
        print(f"[google_ads_service] keyword_planner call={method} at={call['called_at']} ok={'yes' if call['ok'] else 'no'} "
              f"developer_token_header={'yes' if call['developer_token_header_sent'] else 'no'} "
              f"oauth_project={call['oauth_project_number']} google_said={json.dumps(call['google_said'], ensure_ascii=False)}")


def generate_keyword_ideas(refresh_token: str, customer_id: str, keywords: list,
                           language: str = HEBREW, geo: str = ISRAEL) -> list:
    """Keyword Planner (KeywordPlanIdeaService.GenerateKeywordIdeas): Google
    Search ideas for the seed words, each with its monthly searches,
    competition and top-of-page bid range. ONE operation. Whether Google
    answers it is known only by asking: a refusal is raised with Google's own
    message like any other Ads error (never a guessed zero).
    Read-only: nothing is created in the account."""
    data = _planner_call("generateKeywordIdeas", refresh_token, customer_id,
                         {"language": language, "geoTargetConstants": [geo], "keywordPlanNetwork": "GOOGLE_SEARCH",
                          "keywordSeed": {"keywords": [str(k)[:80] for k in list(keywords)[:KEYWORD_IDEAS_MAX]]},
                          "pageSize": KEYWORD_IDEAS_MAX})
    ideas = []
    for item in data.get("results", [])[:KEYWORD_IDEAS_MAX]:
        m = item.get("keywordIdeaMetrics") or {}
        number = lambda key: int(m[key]) if str(m.get(key) or "").lstrip("-").isdigit() else None   # noqa: E731
        ideas.append({"keyword": item.get("text", ""), "monthly_searches": number("avgMonthlySearches"),
                      "competition": m.get("competition") or "", "competition_index": number("competitionIndex"),
                      "low_bid_micros": number("lowTopOfPageBidMicros"),
                      "high_bid_micros": number("highTopOfPageBidMicros")})
    return ideas


KEYWORD_METRICS_MAX = 200


MONTHS = ("JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER")


def monthly_volumes(raw) -> list:
    """Google's monthlySearchVolumes → [{"year", "month", "searches"}], oldest
    first. A month with no readable year, month or count is left out."""
    out = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        month = str(item.get("month") or "").upper()
        year, searches = str(item.get("year") or ""), str(item.get("monthlySearches") if item.get("monthlySearches") is not None else "")
        if month in MONTHS and year.isdigit() and searches.isdigit():
            out.append({"year": int(year), "month": MONTHS.index(month) + 1, "searches": int(searches)})
    return sorted(out, key=lambda r: (r["year"], r["month"]))


def keyword_metrics(refresh_token: str, customer_id: str, keywords: list,
                    language: str = HEBREW, geo: str = ISRAEL) -> dict:
    """Keyword Planner's figures for EXACTLY these phrases
    (KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics) — no ideas, no
    other phrase: {phrase as given: {"monthly_searches", "competition",
    "low_bid_micros", "high_bid_micros"}}. A phrase Google returned no figures
    for is absent; a figure Google did not give is None. Google folds close
    variants into one row (`closeVariants`): each of OUR phrases is matched to
    the row that names it. ONE operation. Read-only. A refusal is raised with
    Google's own message. Each row also carries `monthly`: the months Google
    returned (it returns the last twelve), oldest first, as [{"year", "month"
    (1-12), "searches"}] — a month Google gave no count for is left out."""
    asked = []
    for k in keywords or []:
        k = " ".join(str(k).split())[:80]
        if k and k not in asked:
            asked.append(k)
    asked = asked[:KEYWORD_METRICS_MAX]
    if not asked:
        return {}
    data = _planner_call("generateKeywordHistoricalMetrics", refresh_token, customer_id,
                         {"keywords": asked, "language": language, "geoTargetConstants": [geo], "keywordPlanNetwork": "GOOGLE_SEARCH"})
    out = {}
    for item in data.get("results", []):
        m = item.get("keywordMetrics") or {}
        number = lambda key: int(m[key]) if str(m.get(key) or "").lstrip("-").isdigit() else None   # noqa: E731
        row = {"monthly_searches": number("avgMonthlySearches"), "competition": m.get("competition") or "",
               "low_bid_micros": number("lowTopOfPageBidMicros"), "high_bid_micros": number("highTopOfPageBidMicros"),
               "monthly": monthly_volumes(m.get("monthlySearchVolumes"))}
        names = {" ".join(str(n).split()).lower() for n in [item.get("text", "")] + list(item.get("closeVariants") or [])}
        for phrase in asked:
            if phrase.lower() in names and phrase not in out:
                out[phrase] = row
    return out


def atomic_mutate(refresh_token: str, customer_id: str, mutate_operations: list) -> dict:
    """googleAds:mutate — several resources created/updated in ONE atomic call.
    Operations may reference each other through temporary resource IDs (negative
    numbers, e.g. customers/{cid}/campaignBudgets/-1). All-or-nothing: a failure
    anywhere rolls back everything, so we never strand a half-built campaign."""
    _count_operation(len(mutate_operations or []))
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/googleAds:mutate",
        headers=_headers(refresh_token),
        json={"mutateOperations": mutate_operations},
        timeout=TIMEOUT,
    )
    return _check(response, "atomic mutate")


def set_campaign_status(refresh_token: str, customer_id: str, campaign_id: str, status: str) -> dict:
    """status must be 'PAUSED' or 'ENABLED'."""
    if status not in ("PAUSED", "ENABLED"):
        raise ValueError(f"Invalid campaign status: {status}")
    _count_operation()
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/campaigns:mutate",
        headers=_headers(refresh_token),
        json={
            "operations": [{
                "update": {
                    "resourceName": f"customers/{customer_id}/campaigns/{campaign_id}",
                    "status": status,
                },
                "updateMask": "status",
            }]
        },
        timeout=TIMEOUT,
    )
    return _check(response, "campaign mutate")


# ─── Optimization mutates (autonomous doctrine — see the google-ads skill) ────
# Field masks: REST/JSON uses lowerCamelCase field paths ("amountMicros", not
# "amount_micros") per Google's JSON mapping rule. This is the least-verified
# detail in this module — the existing masks in this file are single words
# ("status"), identical in both casings, so they prove nothing either way.
# First live run: check the error text for FIELD_MASK errors before assuming a
# deeper problem.

def update_campaign_budget(refresh_token: str, customer_id: str,
                           budget_id: str, amount_micros: int) -> dict:
    """Change an existing campaign budget's daily amount. The DAILY figure is
    ours to move; the client's approved MONTHLY total is the ceiling the caller
    must respect (guardrail 1 — this function does not know about it)."""
    _count_operation()
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/campaignBudgets:mutate",
        headers=_headers(refresh_token),
        json={
            "operations": [{
                "update": {
                    "resourceName": f"customers/{customer_id}/campaignBudgets/{budget_id}",
                    "amountMicros": str(int(amount_micros)),
                },
                "updateMask": "amountMicros",
            }]
        },
        timeout=TIMEOUT,
    )
    return _check(response, "campaign budget mutate")


def set_campaign_bid_ceiling(refresh_token: str, customer_id: str,
                             campaign_id: str, ceiling_micros: int) -> dict:
    """Set the max-CPC ceiling on a Maximize Clicks campaign. This is the ONLY
    bid lever available under targetSpend — per-keyword bids do not apply to an
    automated strategy, so there is deliberately no set_keyword_bid()."""
    _count_operation()
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/campaigns:mutate",
        headers=_headers(refresh_token),
        json={
            "operations": [{
                "update": {
                    "resourceName": f"customers/{customer_id}/campaigns/{campaign_id}",
                    "targetSpend": {"cpcBidCeilingMicros": str(int(ceiling_micros))},
                },
                "updateMask": "targetSpend.cpcBidCeilingMicros",
            }]
        },
        timeout=TIMEOUT,
    )
    return _check(response, "campaign bid ceiling mutate")


def mutate_ad_group_criteria(refresh_token: str, customer_id: str, operations: list) -> dict:
    """Keyword-level changes: pause an underperformer (update + status mask),
    or add a winner (create). Caller builds the operations."""
    _count_operation(len(operations or []))
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/adGroupCriteria:mutate",
        headers=_headers(refresh_token),
        json={"operations": operations},
        timeout=TIMEOUT,
    )
    return _check(response, "ad group criteria mutate")


def mutate_ad_group_ads(refresh_token: str, customer_id: str, operations: list) -> dict:
    """Ad-level changes. NOTE: a Responsive Search Ad's headlines/descriptions
    are effectively IMMUTABLE — iterating copy means create-a-new-ad (+ pause or
    remove the old one), never an in-place update of the text."""
    _count_operation(len(operations or []))
    response = httpx.post(
        f"{ADS_BASE_URL}/customers/{customer_id}/adGroupAds:mutate",
        headers=_headers(refresh_token),
        json={"operations": operations},
        timeout=TIMEOUT,
    )
    return _check(response, "ad group ads mutate")
