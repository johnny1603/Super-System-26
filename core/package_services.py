"""What a client's package covers NOW (2026-12-04).

THE HOLE THIS CLOSES. Every package gate reads `client_journey._chosen_package`
(the organic report and audit, branding, the connection checklist, "not in your
package"), and that read knew ONE thing: the package of the ORIGINAL checkout
(or, for an account the owner created, the services ticked on the day it was
created). Whatever was added afterwards — an upgrade paid through the payment
provider, an upgrade the owner closed by hand after an in-chat offer — never
reached it. So the system could sell a service and then refuse to serve it.

THE RULE, FOR EVERY SERVICE, NOT FOR ONE:

    covered = purchased  +  every upgrade since  +  what the owner added
                                                 -  what the owner removed

- `purchased`: the original checkout's package, or the owner's grant.
- upgrades: the payment rows marked `upgrade` since that checkout. A row says
  which services it adds (`services`, written by /api/upgrade-success); an
  older row is read from its tier id or its package name (`upgrade_keys`).
  A row that cannot be read adds NOTHING and is shown to the owner as unmapped.
- the owner's edit: store `client_services:<id>` — the admin client card,
  "services in the package". This is also how an upgrade closed BY HAND (the
  in-chat offers: organic, branding, a new site, automation) takes effect.

`TIER_GRANTS` maps every self-service tier to the services it adds. A new tier
or add-on without an entry fails tests/test_package_services.py.

A TEST ACCOUNT IS A BILLING EXEMPTION, NEVER A GATE EXEMPTION (the owner,
2026-12-04). Nothing here reads `billing_exempt` to decide what is covered. It
is read once: an owner-created account that has no grant row at all may be
given its first services from the same edit (there is no checkout to add to).

A package that cannot be read stays unreadable — {} — and every gate fails
closed, exactly as before. Reads only; the one write is `set_services`.
"""
from datetime import datetime, timezone

SERVICE_NAME = "package_services"
PREFIX = "client_services:"
HISTORY_KEPT = 30

# What each self-service tier ADDS (keys of client_auth.GRANTABLE_SERVICES). `avatar_*` is a prefix.
TIER_GRANTS = {
    "meta_google": ("meta", "google_ads"),
    "meta_google_tiktok": ("meta", "google_ads", "tiktok"),
    "full_seo": ("meta", "google_ads", "tiktok", "organic"),
    "youtube_standalone": ("youtube",),
}
TIER_PREFIX_GRANTS = {"avatar_": ("avatar",)}
# Rows written before 2026-12-04 carry only a package NAME. Add-ons are appended to the name ("X + <add-on>").
NAME_MARKS = (("אווטאר דיגיטלי", ("avatar",)), ("ניהול יוטיוב", ("youtube",)))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _db():
    from agents.client_agent import _db as db
    return db()


def _key(client_id: int) -> str:
    return f"{PREFIX}{int(client_id)}"


def _read(client_id: int) -> dict:
    rows = (_db().table("app_settings").select("value").eq("key", _key(client_id)).limit(1).execute().data) or []
    value = rows[0].get("value") if rows else None
    return value if isinstance(value, dict) else {}


def _write(client_id: int, value: dict):
    _db().table("app_settings").upsert({"key": _key(client_id), "value": value, "updated_at": _now().isoformat()},
                                       on_conflict="key").execute()


def _client(client_id: int) -> dict:
    from agents.client_agent import get_client
    return get_client(int(client_id)) or {}


# ─── The services ────────────────────────────────────────────────────────────

def catalog() -> dict:
    """{key: the service token a package carries for it}. One list: the form
    for a new account, the edit of an existing one and the tier grants."""
    from core.client_auth import GRANTABLE_SERVICES
    return dict(GRANTABLE_SERVICES)


def _tokens(key: str) -> tuple:
    """What in a service line means this key. The website line is matched by
    its own word only: the connection step also lights up on organic (a site
    is needed for it), but organic is not a website purchase."""
    if key == "website":
        return ("website",)
    if key == "organic":
        from core.seo_report import ORGANIC_TOKENS
        return tuple(ORGANIC_TOKENS)
    if key == "branding":
        from core.branding import BRAND_TOKENS
        return tuple(BRAND_TOKENS)
    from core.client_journey import CONNECTION_STEPS
    step = next((s for s in CONNECTION_STEPS if s["key"] == key), None)
    return tuple(step["services"]) if step else (catalog().get(key, key),)


def has(key: str, services) -> bool:
    return any(any(token in str(service).strip().lower() for token in _tokens(key)) for service in services or [])


def keys_in(services) -> list:
    return [key for key in catalog() if has(key, services)]


def tier_keys(tier_id: str):
    """The services a self-service tier adds, or None when the tier is unknown."""
    tier_id = str(tier_id or "")
    if tier_id in TIER_GRANTS:
        return TIER_GRANTS[tier_id]
    return next((keys for prefix, keys in TIER_PREFIX_GRANTS.items() if tier_id.startswith(prefix)), None)


def tier_services(tier_id: str) -> list:
    """The service tokens /api/upgrade-success records on the payment row."""
    names = catalog()
    return [names[key] for key in tier_keys(tier_id) or ()]


def upgrade_keys(details: dict) -> tuple:
    """(keys, how) for one upgrade payment row. how: "recorded" (the row says
    it) | "tier" | "name" (older rows) | "unmapped" (adds nothing, shown to the
    owner — never guessed)."""
    details = details or {}
    if isinstance(details.get("services"), list):
        return tuple(keys_in(details["services"])), "recorded"
    keys = tier_keys(details.get("tier_id"))
    if keys is not None:
        return tuple(keys), "tier"
    name = str(details.get("package_name") or "").strip()
    if name:
        try:
            from agents.onboarding_agent import get_upgrade_tiers
            for tier in get_upgrade_tiers():
                if name == tier["name"]:
                    return tuple(tier_keys(tier["id"]) or ()), "name"
        except Exception as e:
            print(f"[{SERVICE_NAME}] tier names unreadable ({type(e).__name__})")
        found = tuple(key for mark, keys in NAME_MARKS if mark in name for key in keys)
        if found:
            return found, "name"
    return (), "unmapped"


# ─── The one rule ────────────────────────────────────────────────────────────

def _merge(services: list, add_keys, remove_keys) -> list:
    names = catalog()
    out = [s for s in services if not any(has(key, [s]) for key in remove_keys)]
    for key in add_keys:
        if key in names and key not in remove_keys and not has(key, out):
            out.append(names[key])
    return out


def adjustments(client_id: int) -> dict:
    value = _read(client_id)
    names = catalog()
    return {"add": [k for k in value.get("add") or [] if k in names],
            "remove": [k for k in value.get("remove") or [] if k in names],
            "history": list(value.get("history") or [])}


def apply(client_id: int, package: dict, upgrades: list) -> dict:
    """The package every gate reads: purchased + upgrades + the owner's edit.
    {} (unreadable / nothing bought) stays {} — except an owner-created account
    with no grant row, which may get its first services from the owner's edit.
    An edit that cannot be read makes the package unreadable (fail closed)."""
    try:
        edit = adjustments(client_id)
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: the owner's edit is unreadable ({type(e).__name__}) - package unreadable")
        return {}
    package = dict(package or {})
    if not package:
        if not edit["add"]:
            return {}
        try:
            if _client(client_id).get("billing_exempt") is not True:
                return {}                  # a paying client's unreadable purchase is never replaced by an edit
        except Exception:
            return {}
        package = {"id": "admin_grant", "name": "חשבון פנימי — ללא חיוב", "recommended_services": [],
                   "monthly_breakdown": {}, "billing_exempt": True}
    upgrade_add = [key for row in upgrades or [] for key in upgrade_keys(row.get("details") or row)[0]]
    services = _merge(list(package.get("recommended_services") or []), upgrade_add, ())
    package["recommended_services"] = _merge(services, edit["add"], edit["remove"])
    return package


# ─── The owner's view and edit ───────────────────────────────────────────────

def view(client_id: int) -> dict:
    """Everything the owner needs to SEE what the gates read for this client:
    where the package comes from, each upgrade row and how it was read, his
    own edit, the result, and what each package gate answers. Reads only."""
    from core import branding, client_journey, seo_report
    client = _client(client_id)
    purchased, upgrades = client_journey._purchased(client_id)
    base = list((purchased or {}).get("recommended_services") or [])
    rows = []
    for row in upgrades:
        details = row.get("details") or {}
        keys, how = upgrade_keys(details)
        rows.append({"at": row.get("created_at") or "", "package_name": details.get("package_name") or "",
                     "tier_id": details.get("tier_id") or "", "adds": list(keys), "read_from": how})
    edit = adjustments(client_id)
    effective = list((apply(client_id, purchased, upgrades) or {}).get("recommended_services") or [])
    upgrade_set = {key for row in rows for key in row["adds"]}
    options = []
    for key, token in catalog().items():
        on = has(key, effective)
        source = ""
        if on:
            source = "owner" if key in edit["add"] and not has(key, base) and key not in upgrade_set else (
                "purchased" if has(key, base) else "upgrade")
        elif key in edit["remove"]:
            source = "removed_by_owner"
        options.append({"key": key, "token": token, "on": on, "source": source})
    exempt = client.get("billing_exempt") is True
    return {
        "client_id": int(client_id), "billing_exempt": exempt,
        "source": "none" if not purchased else ("owner_grant" if purchased.get("id") == "admin_grant" else "checkout"),
        "readable": bool(purchased) or bool(effective),
        "purchased": base, "upgrades": rows, "unmapped_upgrades": sum(1 for r in rows if r["read_from"] == "unmapped"),
        "owner_edit": edit, "effective": effective, "options": options,
        "gates": {
            "organic": seo_report.covered(effective),
            "branding_by_package": branding.covered(effective),
            # said as it is: core/branding treats an internal account as covered whatever its package says
            "branding_internal_bypass": exempt,
            "not_in_package": client_journey.capabilities_outside(effective),
        },
    }


def set_services(client_id: int, keys: list, by: str = "owner") -> dict:
    """The owner sets which services the account has. Stored as the DIFFERENCE
    from what was purchased and upgraded, so a later upgrade still adds to it.
    Raises ValueError on an unknown key or on a paying client whose purchase
    cannot be read (nothing to edit against)."""
    from core import client_journey
    names = catalog()
    keys = list(dict.fromkeys(str(k) for k in keys or []))
    unknown = [k for k in keys if k not in names]
    if unknown:
        raise ValueError("unknown_service:" + ",".join(unknown))
    client = _client(client_id)
    if not client:
        raise ValueError("no_client")
    purchased, upgrades = client_journey._purchased(client_id)
    if not purchased and client.get("billing_exempt") is not True:
        raise ValueError("purchase_unreadable")
    upgrade_add = [key for row in upgrades for key in upgrade_keys(row.get("details") or {})[0]]
    base = _merge(list((purchased or {}).get("recommended_services") or []), upgrade_add, ())
    had = set(keys_in(base))
    value = _read(client_id)
    add, remove = sorted(set(keys) - had), sorted(had - set(keys))
    history = list(value.get("history") or [])
    history.append({"at": _now().isoformat(), "by": by, "add": add, "remove": remove})
    _write(client_id, {"add": add, "remove": remove, "history": history[-HISTORY_KEPT:]})
    print(f"[{SERVICE_NAME}] client {client_id}: services edited by {by} (add {add}, remove {remove})")
    return view(client_id)
