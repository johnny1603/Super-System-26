"""Google PageSpeed Insights for ONE page (2026-12-03, used by core/seo_audit).

One anonymous GET per page and device; the optional env var PAGESPEED_API_KEY
is sent when it exists (not registered in keys_agent: its absence is not an
error). What comes back is kept as measured; anything else raises and the
caller reports the figure as not measured — never an estimate.
"""
import os

SERVICE_NAME = "pagespeed"
ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
KEY_ENV = "PAGESPEED_API_KEY"
TIMEOUT_SECONDS = 60
STRATEGIES = ("mobile", "desktop")


class NotMeasured(RuntimeError):
    """The service gave no usable answer. `.said` = its own words when it gave any."""

    def __init__(self, said: str = ""):
        self.said = str(said or "")[:300]
        super().__init__(self.said or "no usable answer")


def _get(params: dict) -> tuple:
    import httpx
    response = httpx.get(ENDPOINT, params=params, timeout=TIMEOUT_SECONDS)
    try:
        body = response.json()
    except Exception:
        body = {}
    return (body if isinstance(body, dict) else {}), response.status_code


# The real-visitor ("field") metrics, by the key the service returns them under. Each is kept exactly as reported:
# `percentile` is the service's own number in the service's own scale (we convert nothing), `category` its own word.
FIELD_METRICS = {"lcp": "LARGEST_CONTENTFUL_PAINT_MS", "cls": "CUMULATIVE_LAYOUT_SHIFT_SCORE", "inp": "INTERACTION_TO_NEXT_PAINT"}


def _field(body: dict) -> dict:
    """{"scope": "page" | "site", "lcp": {"percentile", "category"}, ...} — only the metrics the service returned.
    {} when it returned none (a page with too few real visits has none; that is not a zero)."""
    seen = body.get("loadingExperience") or {}
    metrics = seen.get("metrics") or {}
    out = {}
    for name, key in FIELD_METRICS.items():
        item = metrics.get(key) or {}
        if item.get("percentile") is not None:
            out[name] = {"percentile": item.get("percentile"), "category": str(item.get("category") or "")}
    if out:
        out["scope"] = "site" if seen.get("origin_fallback") else "page"
    return out


def measure(url: str, strategy: str = "mobile") -> dict:
    """{"score": 0-100, "lcp_ms", "cls", "field", "strategy"} for one page, as
    the service reported them. `score`, `lcp_ms` and `cls` are the lab run;
    `field` is what real visitors measured, when the service has it. A metric
    that did not come back is None / absent — never a number of ours."""
    if strategy not in STRATEGIES:
        raise ValueError(strategy)
    params = {"url": url, "strategy": strategy, "category": "performance"}
    key = os.environ.get(KEY_ENV, "").strip()
    if key:
        params["key"] = key
    body, status = _get(params)
    lighthouse = body.get("lighthouseResult") or {}
    score = ((lighthouse.get("categories") or {}).get("performance") or {}).get("score")
    if status != 200 or score is None:
        raise NotMeasured(((body.get("error") or {}).get("message")) or f"HTTP {status}")
    audits = lighthouse.get("audits") or {}
    lcp = (audits.get("largest-contentful-paint") or {}).get("numericValue")
    cls = (audits.get("cumulative-layout-shift") or {}).get("numericValue")
    return {"score": int(round(float(score) * 100)), "lcp_ms": int(lcp) if lcp is not None else None,
            "cls": round(float(cls), 3) if cls is not None else None, "field": _field(body), "strategy": strategy}
