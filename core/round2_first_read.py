"""The owner's read-out of ONE client's Search Console and Analytics
connections, for the first live runs (docs/GOOGLE-ROUND2.md §First live
connection). Admin only: `GET /api/admin/round2/first-read/{client_id}`,
`scripts/round2_first_read.sh CLIENT_ID`.

Reads only, through the client's own grants, by the SAME readers the
Performance page uses (rank_tracking.organic_table, site_traffic.traffic) —
so what it prints is what the page would show, plus what the page hides: the
exact failure text of a call that broke. Never returns a token. Never raises:
every part that failed says so by name.

VERIFICATION STATUS: never run with a live grant.
"""
SERVICE_NAME = "round2_first_read"


def _failure(e: Exception) -> dict:
    return {"error": type(e).__name__, "said": str(e)[:400],
            "http_status": getattr(e, "status", None), "google_reason": getattr(e, "google_reason", "") or ""}


def _rows(client_id: int) -> dict:
    from agents.client_agent import get_accounts
    wanted = ("search_console", "google_analytics")
    out = {}
    for platform in wanted:
        rows = sorted((r for r in get_accounts(client_id) if r.get("platform") == platform), key=lambda r: int(r.get("id") or 0))
        if rows:        # the NEWEST row is the one every write and every read uses; more than one row is said
            out[platform] = {"status": rows[-1].get("status"), "chosen": rows[-1].get("account_id") or "",
                             "rows_for_this_platform": len(rows), "older_rows": [r.get("status") for r in rows[:-1]]}
    return out


def _search_console(client_id: int, row: dict) -> dict:
    from core import rank_tracking, search_console_service as sc
    from core.round2_flags import search_console_enabled
    out = {"flag_on": search_console_enabled(), "connection": row or None}
    if not out["flag_on"] or not row:
        return out
    from core.secrets_vault import get_client_secret
    try:
        sites = sc.list_verified_sites(get_client_secret(client_id, "search_console", any_status=True))
        out["properties"] = [{"site_url": s["site_url"], "permission": s["permission"],
                              "kind": "domain" if sc.is_domain_property(s["site_url"]) else "url_prefix"} for s in sites]
    except Exception as e:
        out["properties_error"] = _failure(e)
    targets = rank_tracking.get_target_keywords(client_id)
    out["target_phrases"] = {"source": targets.get("source"), "count": len(targets["keywords"]),
                             "phrases": [k["keyword"] for k in targets["keywords"]]}
    if row.get("status") != "active" or not row.get("chosen"):
        out["read"] = "no property chosen yet: nothing is read until the client picks one on the card"
        return out
    provider = next(p for p in rank_tracking.PROVIDERS if p.id == "search_console")
    provider.forget(client_id)                      # a first read is a fresh read
    try:
        got = provider.get_positions(client_id, [k["keyword"] for k in targets["keywords"]])
        out["read"] = provider.last_read.get(client_id)
        out["rows"] = [{"phrase": k, **v} for k, v in got.items()]
    except Exception as e:
        out["read_error"] = _failure(e)
    return out


def _analytics(client_id: int, row: dict) -> dict:
    from core import analytics_service as ga, site_traffic
    from core.round2_flags import analytics_enabled
    out = {"flag_on": analytics_enabled(), "connection": row or None}
    if not out["flag_on"] or not row:
        return out
    from core.secrets_vault import get_client_secret
    try:
        token = get_client_secret(client_id, "google_analytics", any_status=True)
        out["properties"] = ga.list_properties(token)
    except Exception as e:
        out["properties_error"] = _failure(e)
        return out
    prop = row.get("chosen") or ""
    if row.get("status") != "active" or not prop.startswith("properties/"):
        out["read"] = "no property chosen yet: nothing is read until the client picks one on the card"
        return out
    # Each call apart, so the one that breaks is named (the page's reader folds them into one reason)
    try:
        out["key_events"] = ga.list_key_events(token, prop)
    except Exception as e:
        out["key_events_error"] = _failure(e)
    try:
        first = site_traffic._first_data_date(token, prop)
        out["first_data_date"] = first.isoformat() if first else None
    except Exception as e:
        out["first_data_error"] = _failure(e)
        return out
    if first is None:
        out["read"] = "the property has never recorded a session: the page says 'no data yet', no number"
        return out
    try:
        out["organic_search"] = site_traffic._read_organic(token, prop, first)
    except Exception as e:
        out["organic_search_error"] = _failure(e)
    t = site_traffic.traffic(client_id, force_refresh=True)
    out["page_read"] = ({"error": True, "reason": t.get("reason"), "said": t.get("said")} if t.get("error") else
                        {"windows": t.get("windows"), "sources": t.get("sources"), "pulled_at": t.get("pulled_at")})
    return out


def report(client_id: int) -> dict:
    client_id = int(client_id)
    try:
        rows = _rows(client_id)
    except Exception as e:
        return {"client_id": client_id, "error": f"connections unreadable ({type(e).__name__})"}
    out = {"client_id": client_id}
    for name, reader, platform in (("search_console", _search_console, "search_console"),
                                   ("analytics", _analytics, "google_analytics")):
        try:
            out[name] = reader(client_id, rows.get(platform))
        except Exception as e:
            out[name] = {"failed": _failure(e)}
    return out
