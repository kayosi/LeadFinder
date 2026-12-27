"""Google PageSpeed Insights (Lighthouse) client. Only real API responses are ever stored."""
from __future__ import annotations

import logging
from typing import Optional

import requests

from ..errors import ProviderError
from ..util import iso, utcnow

log = logging.getLogger(__name__)
API = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


def _score(cats: dict, key: str) -> Optional[int]:
    s = (cats.get(key) or {}).get("score")
    return None if s is None else round(s * 100)


def run_psi(url: str, *, api_key: str = "", strategy: str = "mobile", timeout: float = 90,
            session: Optional[requests.Session] = None) -> dict:
    params = [("url", url), ("strategy", strategy), ("category", "performance"), ("category", "accessibility"),
              ("category", "seo"), ("category", "best-practices")]
    if api_key:
        params.append(("key", api_key))
    try:
        r = (session or requests).get(API, params=params, timeout=timeout)
    except (requests.Timeout, requests.ConnectionError) as e:
        raise ProviderError(f"PageSpeed Insights unreachable ({type(e).__name__}).", retryable=True) from None
    if r.status_code != 200:
        msg = ""
        try:
            msg = r.json().get("error", {}).get("message", "")
        except Exception:
            pass
        hint = " (quota exceeded - add PAGESPEED_API_KEY or try later)" if r.status_code == 429 else ""
        raise ProviderError(f"PageSpeed Insights error {r.status_code}{hint}: {msg[:140]}".strip(), code="provider_rejected")
    try:
        lh = r.json()["lighthouseResult"]
    except (ValueError, KeyError):
        raise ProviderError("PageSpeed Insights returned an unexpected response.") from None
    if lh.get("runtimeError"):
        raise ProviderError("Lighthouse could not load the page: " + str(lh["runtimeError"].get("message", ""))[:140])
    cats, audits = lh.get("categories", {}), lh.get("audits", {})

    def metric(key):
        v = (audits.get(key) or {}).get("numericValue")
        return None if v is None else round(v, 3 if key == "cumulative-layout-shift" else 0)

    return {
        "strategy": strategy, "performance": _score(cats, "performance"), "accessibility": _score(cats, "accessibility"),
        "seo": _score(cats, "seo"), "best_practices": _score(cats, "best-practices"),
        "metrics": {"fcp_ms": metric("first-contentful-paint"), "lcp_ms": metric("largest-contentful-paint"),
                    "tbt_ms": metric("total-blocking-time"), "cls": metric("cumulative-layout-shift"),
                    "speed_index_ms": metric("speed-index")},
        "lighthouse_version": lh.get("lighthouseVersion"), "fetched_at": iso(utcnow()), "source": "PageSpeed Insights API",
    }
