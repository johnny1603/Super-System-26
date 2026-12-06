"""A business's Google reviews, READ LIVE (2026-12-07, the deep characterization: "check, don't ask").

The account manager never asks an owner how his reviews are. We find the business's place on Google Maps, read
its rating and its latest reviews, and the manager comes back with what he saw.

HOW THE PLACE IS FOUND
  1. Text Search, ids only (no charge on the price list) for the business's name.
  2. Place Details on the first candidates (at most CANDIDATES), until one whose own website is the client's site.
     THE MATCH IS THE SITE: a place that does not name the client's site is not treated as his.
  3. The place id of the match is kept (`google_place:<client_id>`), so the next read is ONE request.

THE TERMS, as code (Places API policies, read 2026-12-07):
  - "You can therefore store place ID values indefinitely."                      -> the id is the ONLY thing kept.
  - "don't pre-fetch, index, store, or redistribute Google Maps Content", "or copy and save business names,
    addresses, or user reviews"                                                  -> nothing else is stored here.
  - "Don't create content based on Google Maps Content."                         -> OUR CONCLUSION from a read
    ("strong", "complaints about deliveries") is NOT stored either; it is formed again from a fresh read.
  - The terms themselves, read in full on 2026-12-07: Terms of Service 3.2.3(b) "Customer will not cache Google Maps
    Content except as expressly permitted under the Maps Service Specific Terms"; Service Specific Terms 3 (the place
    id may be cached) and 15.3 (Places: latitude and longitude, 30 days) are the whole permission. "Google Maps
    Content" is "any content provided through the Services ... including ... places data", so THE RATING AND THE
    NUMBER OF RATERS ARE INSIDE IT: nothing permits keeping them, and nothing treats them apart from review text.
    3.2.3(c)(vii) forbids using the content "to improve machine learning and artificial intelligence models,
    including to train": a read handed to the model for one reply trains nothing, and is never kept for training.
  - The conversation's own record follows the same line: agents/interview_agent.for_history.
  - Reviews shown to anyone carry their author and the words "Google Maps" (ATTRIBUTION).

GOOGLE'S OWN AI SUMMARY (`reviewSummary`): the documentation's table of supported languages and regions does not
list Hebrew or Israel (read 2026-12-07). It is still asked for - same price tier - so the live answer settles it;
when it does not come back the manager summarises what he read HIMSELF and says it is his own reading.

COST: Place Details at the Enterprise + Atmosphere tier, list price in core/third_party_pricing. Recorded per
client under FEATURE. The Gmail-agent package's budget is not touched; the global daily brake is.
"""
from datetime import datetime, timezone
from urllib.parse import urlparse

SERVICE_NAME = "google_reviews"
FEATURE = "characterization_reviews"
PLACE_PREFIX = "google_place:"           # app_settings: {"place_id", "matched_by", "at"} - the id only
CANDIDATES = 3                           # details requests at most while looking for the place
REVIEW_CHARS = 500
BASE_FIELDS = ("id", "displayName", "websiteUri", "formattedAddress", "primaryType", "businessStatus", "googleMapsUri",
               "regularOpeningHours", "rating", "userRatingCount", "reviews")
SUMMARY_FIELD = "reviewSummary"
RULE = ("`google_reviews` is what WE read on Google Maps a moment ago, for this turn only. The rating and the count are "
        "Google's; the reviews are the newest few Google returned, not all of them. Say what you saw in your own words; "
        "never quote a reviewer by name. When `google_summary` is empty, any summary is YOUR reading of these few reviews "
        "and you say so.")


# ─── Doors (each one is replaced in the tests) ───────────────────────────────

def _db():
    from agents.client_agent import _db as db
    return db()


def _setting_read(key: str):
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    return rows[0].get("value") if rows else None


def _setting_write(key: str, value: dict):
    _db().table("app_settings").upsert({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
                                       on_conflict="key").execute()


def _client(client_id: int) -> dict:
    from agents.client_agent import get_client
    return get_client(client_id) or {}


def _site(client_id: int) -> str:
    from core import prescan
    return str(prescan._site_connection(client_id)[0] or "")


def _search(client_id: int, query: str) -> list:
    from core import places_service
    return places_service.search_text(client_id, query, fields=("id",), feature=FEATURE)


def _details(client_id: int, place_id: str, fields) -> dict:
    from core import places_service
    return places_service.place_details(client_id, place_id, fields, feature=FEATURE, atmosphere=True)


def enabled() -> bool:
    try:
        from core import places_service
        return bool(places_service._key())
    except Exception:
        return False


# ─── Finding the place ───────────────────────────────────────────────────────

def domain(url) -> str:
    text = str(url or "").strip().lower()
    if not text:
        return ""
    host = urlparse(text if "//" in text else "//" + text).netloc.split(":")[0]
    return host[4:] if host.startswith("www.") else host


def remembered(client_id: int) -> dict:
    try:
        value = _setting_read(f"{PLACE_PREFIX}{int(client_id)}")
        return value if isinstance(value, dict) and value.get("place_id") else {}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the kept place id was not read ({type(e).__name__})")
        return {}


def _remember(client_id: int, place_id: str, matched_by: str):
    try:
        _setting_write(f"{PLACE_PREFIX}{int(client_id)}", {"place_id": place_id, "matched_by": matched_by,
                                                           "at": datetime.now(timezone.utc).isoformat()})
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the place id was not kept ({type(e).__name__})")


def _read_place(client_id: int, place_id: str) -> tuple:
    """(the place, was Google's summary field accepted). The summary field is asked for; a request Google refuses
    because of it is sent once more without it."""
    try:
        return _details(client_id, place_id, BASE_FIELDS + (SUMMARY_FIELD,)), True
    except Exception as e:
        if "HTTP 400" not in str(e):
            raise
        print(f"[{SERVICE_NAME}] client {client_id}: the request with Google's summary field was refused; read without it")
        return _details(client_id, place_id, BASE_FIELDS), False


def _shape(place: dict, matched_by: str, summary_asked: bool) -> dict:
    name = ((place.get("displayName") or {}).get("text") or "")
    reviews = []
    for r in (place.get("reviews") or [])[:5]:
        text = ((r.get("originalText") or r.get("text") or {}).get("text") or "")
        reviews.append({"stars": r.get("rating"), "when": r.get("relativePublishTimeDescription") or "",
                        "published": str(r.get("publishTime") or "")[:10],
                        "language": (r.get("originalText") or r.get("text") or {}).get("languageCode") or "",
                        "text": " ".join(text.split())[:REVIEW_CHARS],
                        "author": ((r.get("authorAttribution") or {}).get("displayName") or ""),
                        "link": r.get("googleMapsUri") or ""})
    summary = place.get(SUMMARY_FIELD) or {}
    return {"available": True, "source": "Google Maps", "read_at": datetime.now(timezone.utc).isoformat()[:16],
            "matched_by": matched_by, "place_id": place.get("id") or "", "name": name,
            "address": place.get("formattedAddress") or "", "kind": place.get("primaryType") or "",
            "status": place.get("businessStatus") or "", "has_opening_hours": bool(place.get("regularOpeningHours")),
            "website": place.get("websiteUri") or "", "maps_link": place.get("googleMapsUri") or "",
            "rating": place.get("rating"), "ratings_count": place.get("userRatingCount"),
            "reviews": reviews,
            "google_summary": ((summary.get("text") or {}).get("text") or "") if isinstance(summary, dict) else "",
            "google_summary_disclosure": ((summary.get("disclosureText") or {}).get("text") or "") if isinstance(summary, dict) else "",
            "google_summary_asked": summary_asked}


def read(client_id: int, query: str = "", by_owner: bool = False) -> dict:
    """The business's place on Google Maps, read NOW. Nothing of it is stored but the place id.
    {"available": True, ...} or {"available": False, "why": no_key | no_name | not_found | no_site_match | failed}.
    `query` replaces the business's name in the search; `by_owner` = the owner himself named this profile, so the
    first result is his even when it names no site. Never raises."""
    client_id = int(client_id)
    if not enabled():
        return {"available": False, "why": "no_key"}
    try:
        kept = remembered(client_id) if not query else {}
        if kept:
            place, asked = _read_place(client_id, kept["place_id"])
            return _shape(place, kept.get("matched_by") or "site", asked)
        name = " ".join(str(query or _client(client_id).get("business_name") or "").split())
        if not name:
            return {"available": False, "why": "no_name"}
        site = domain(_site(client_id))
        ids = [p.get("id") for p in (_search(client_id, name) or []) if p.get("id")][:CANDIDATES]
        if not ids:
            return {"available": False, "why": "not_found", "searched_for": name}
        for index, place_id in enumerate(ids):
            place, asked = _read_place(client_id, place_id)
            if site and domain(place.get("websiteUri")) == site:
                _remember(client_id, place_id, "site")
                return _shape(place, "site", asked)
            if by_owner and index == 0:
                _remember(client_id, place_id, "owner")
                return _shape(place, "owner", asked)
        return {"available": False, "why": "no_site_match", "searched_for": name, "candidates": len(ids), "site": site}
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the reviews were not read ({type(e).__name__}: {str(e)[:200]})")
        return {"available": False, "why": "failed", "detail": f"{type(e).__name__}: {str(e)[:200]}"}


def for_prompt(got: dict) -> dict:
    """What the manager is given for ONE turn: no reviewer names, no links."""
    if not (got or {}).get("available"):
        return {}
    return {"read_at": got.get("read_at"), "where": "Google Maps", "rating": got.get("rating"),
            "ratings_count": got.get("ratings_count"),
            "latest_reviews": [{"stars": r.get("stars"), "when": r.get("when"), "text": r.get("text")} for r in got.get("reviews") or []],
            "google_summary": got.get("google_summary") or "",
            "physical_place": {"address_listed": bool(got.get("address")), "has_opening_hours": got.get("has_opening_hours"),
                               "kind": got.get("kind"), "status": got.get("status")},
            "rule": RULE}


def check(client_id: int, query: str = "") -> dict:
    """scripts/reviews_check.sh: one live read, shown to the admin WITH its attribution. Nothing stored but the id."""
    from core import places_service
    got = read(client_id, query=query, by_owner=bool(query))
    nis, usd = places_service.request_cost("place_details_enterprise_atmosphere")
    return {"result": got, "attribution": places_service.ATTRIBUTION, "list_price_per_details_request_usd": usd,
            "kept": remembered(client_id), "site_on_file": domain(_site_safe(client_id))}


TRACE_FIELDS = ("id", "displayName", "formattedAddress")


def trace(client_id: int, query: str = "") -> dict:
    """scripts/reviews_trace.sh: is an empty search OUR request or Google's answer? The name is searched four ways and
    each request body and raw answer is returned as it was: (1) exactly what `read` sends (ids only); (2) the same
    body, asking for names too; (3) WITHOUT the region and the language; (4) with businesses that show no address.
    Nothing is stored - not even the place id - and nothing reaches the client. Never raises."""
    from core import places_service as ps
    client_id = int(client_id)
    if not enabled():
        return {"available": False, "why": "no_key"}
    try:
        name = " ".join(str(query or _client(client_id).get("business_name") or "").split())
    except Exception as e:
        return {"available": False, "why": "failed", "detail": f"{type(e).__name__}: {str(e)[:200]}"}
    if not name:
        return {"available": False, "why": "no_name"}
    sent = ps.text_search_body(name)
    variants = (("as_sent_today", sent, ("id",)),
                ("as_sent_today_with_names", sent, TRACE_FIELDS),
                ("without_region_and_language", ps.text_search_body(name, language="", region=""), TRACE_FIELDS),
                ("with_businesses_that_show_no_address", ps.text_search_body(name, service_area=True), TRACE_FIELDS))
    runs = []
    for label, body, fields in variants:
        try:
            runs.append(dict(ps.search_text_trace(client_id, body, fields, feature=FEATURE), variant=label))
        except Exception as e:
            runs.append({"variant": label, "body": body, "error": f"{type(e).__name__}: {str(e)[:300]}"})
    return {"available": True, "searched_for": name, "site_on_file": domain(_site_safe(client_id)),
            "we_send": {"regionCode": sent.get("regionCode"), "languageCode": sent.get("languageCode")}, "runs": runs}


def _site_safe(client_id: int) -> str:
    try:
        return _site(client_id)
    except Exception:
        return ""
