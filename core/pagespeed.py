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


def measure(url: str, strategy: str = "mobile") -> dict:
    """{"score": 0-100, "lcp_ms", "strategy"} for one page, as the service reported them."""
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
    lcp = ((lighthouse.get("audits") or {}).get("largest-contentful-paint") or {}).get("numericValue")
    return {"score": int(round(float(score) * 100)), "lcp_ms": int(lcp) if lcp is not None else None, "strategy": strategy}
