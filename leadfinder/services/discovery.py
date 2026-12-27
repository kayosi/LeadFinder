"""Lead discovery: request validation, cost estimation and the search loop."""
from __future__ import annotations

import itertools
import logging
import time
from typing import Optional

from sqlalchemy import func, select

from ..config import Config
from ..db import Database
from ..errors import ProviderError, ProviderNotConfigured, ValidationError
from ..jobs import JobCancelled, JobContext
from ..models import Campaign, CampaignMember, Lead, SearchHistory, SearchResult
from ..providers import ProviderRegistry, SearchParams
from ..util import utcnow
from ..validation import get_bool, get_choice, get_float, get_int, get_str, require_json
from .catalog import COUNTRIES
from . import quota
from .ingest import upsert_place
from .normalize import classify_website

log = logging.getLogger(__name__)

WEBSITE_FILTERS = ["any", "no_website", "social_only", "has_website", "missing"]
BUSINESS_STATUS_FILTERS = ["OPERATIONAL", "CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY", "any"]


def _list(d: dict, key: str, max_items: int, max_len: int = 120) -> list:
    v = d.get(key) or []
    if isinstance(v, str):
        v = [x for x in v.replace("\n", ",").split(",")]
    if not isinstance(v, list):
        raise ValidationError(f"'{key}' must be a list.")
    out = []
    for x in v:
        if not isinstance(x, str):
            raise ValidationError(f"'{key}' must contain strings.")
        x = x.strip()
        if x and x.lower() not in [o.lower() for o in out]:
            if len(x) > max_len:
                raise ValidationError(f"Item in '{key}' is too long.")
            out.append(x)
    if len(out) > max_items:
        raise ValidationError(f"Too many entries in '{key}' (max {max_items}).")
    return out


def parse_search_request(data) -> dict:
    """Validate the Find Leads form and return a normalised, JSON-serialisable dict."""
    d = require_json(data)
    categories = _list(d, "categories", 25)
    if not categories:
        raise ValidationError("Choose or type at least one business category.", details={"categories": "required"})
    country = get_str(d, "country", max_len=80)
    code = get_str(d, "country_code", max_len=2).upper() or COUNTRIES.get(country, "")
    if code and (len(code) != 2 or not code.isalpha()):
        raise ValidationError("Country code must be 2 letters (ISO 3166-1 alpha-2).")
    region = get_str(d, "region", max_len=120)
    cities = _list(d, "cities", 50)
    customs = _list(d, "custom_locations", 50, max_len=200)
    lat = get_float(d, "latitude", min_value=-90, max_value=90)
    lng = get_float(d, "longitude", min_value=-180, max_value=180)
    radius = get_int(d, "radius_m", min_value=100, max_value=50000)
    if radius and (lat is None or lng is None):
        raise ValidationError("A search radius needs a centre point: enter latitude and longitude.",
                              details={"radius_m": "needs latitude/longitude"})
    if (lat is None) != (lng is None):
        raise ValidationError("Enter both latitude and longitude.")
    if not (cities or customs or region or country or (lat is not None)):
        raise ValidationError("Choose a location: country, region, city or a custom location.",
                              details={"location": "required"})
    provider = get_str(d, "provider", default="google_places")
    return {
        "provider": provider, "industry": get_str(d, "industry", max_len=120), "categories": categories,
        "country": country, "country_code": code, "region": region, "cities": cities,
        "custom_locations": customs, "latitude": lat, "longitude": lng, "radius_m": radius,
        "keywords": get_str(d, "keywords", max_len=120), "language": get_str(d, "language", max_len=10),
        "website_filter": get_choice(d, "website_filter", WEBSITE_FILTERS, default="any"),
        "business_status": get_choice(d, "business_status", BUSINESS_STATUS_FILTERS, default="OPERATIONAL"),
        "max_requests": get_int(d, "max_requests", default=100, min_value=1, max_value=5000),
        "force": get_bool(d, "force", False),
        "campaign_id": get_int(d, "campaign_id", min_value=1),
    }


def expand_searches(req: dict) -> list:
    """Category x location combinations -> list of (SearchParams, meta)."""
    if req["cities"] or req["custom_locations"]:
        locs = [("city", c) for c in req["cities"]] + [("custom", c) for c in req["custom_locations"]]
    else:
        locs = [("area", "")]
    out = []
    for cat, (kind, loc) in itertools.product(req["categories"], locs):
        center = (req["latitude"], req["longitude"]) if req["latitude"] is not None else None
        params = SearchParams(
            category=cat, country=req["country"], country_code=req["country_code"], region=req["region"],
            city=loc if kind == "city" else "", custom_location=loc if kind == "custom" else "",
            radius_m=req["radius_m"], center=center, keywords=req["keywords"], language=req["language"])
        if not params.location_text() and center:
            params.custom_location = f"{center[0]},{center[1]}"
        out.append(params)
    return out


def signature(provider: str, params: SearchParams, website_filter: str) -> str:
    return f"{provider}|{params.text_query().lower()}|r{params.radius_m or 0}|{website_filter}"


def already_searched(session, sig: str) -> bool:
    return session.scalar(select(SearchHistory.id).where(
        SearchHistory.signature == sig, SearchHistory.status == "completed").limit(1)) is not None


def check_provider_supports(provider, req: dict) -> None:
    if req["radius_m"] and not provider.supports_radius:
        raise ValidationError(f"{provider.label} does not support radius search.", details={"radius_m": "not supported by this provider"})


def estimate(db: Database, registry: ProviderRegistry, config: Config, req: dict) -> dict:
    provider = registry.get(req["provider"])
    check_provider_supports(provider, req)
    searches = expand_searches(req)
    with db.session() as s:
        skipped = 0 if req["force"] else sum(
            1 for p in searches if already_searched(s, signature(req["provider"], p, req["website_filter"])))
        q = quota.limits(s, config)[req["provider"]] if req["provider"] in quota.KNOWN else {"monthly_limit": 0, "enforce": False, "used": 0, "remaining": None}
    runnable = len(searches) - skipped
    worst = runnable * provider.max_pages()
    planned = min(worst, req["max_requests"])
    over = bool(q["monthly_limit"]) and q["used"] + planned > q["monthly_limit"]
    return {"searches": len(searches), "already_searched": skipped, "to_run": runnable,
            "max_requests": planned, "uncapped_requests": worst,
            "used_this_month": q["used"], "monthly_limit": q["monthly_limit"], "enforced": q["enforce"],
            "remaining": q["remaining"], "over_budget": over,
            "blocked": bool(q["enforce"] and q["monthly_limit"] and q["used"] >= q["monthly_limit"]),   # partial budget: run is capped mid-search instead
            "monthly_free_requests": q["monthly_limit"],
            "provider_configured": provider.is_configured(), "supports_pagination": provider.supports_pagination}


def _passes_filters(place, req) -> bool:
    bs = req["business_status"]
    if bs != "any" and (place.business_status or "OPERATIONAL") != bs:
        return False
    wf = req["website_filter"]
    if wf == "any":
        return True
    ws = classify_website(place.website)
    return ws in ("no_website", "social_only") if wf == "missing" else ws == wf


def run_search_job(db: Database, registry: ProviderRegistry, config: Config,
                   ctx: JobContext, req: dict) -> dict:
    provider = registry.get(req["provider"])
    if not provider.is_configured():
        raise ProviderNotConfigured("GOOGLE_PLACES_API_KEY is not set." if provider.name == "google_places"
                                    else f"Provider {provider.label} is not configured.")
    check_provider_supports(provider, req)
    searches = expand_searches(req)
    with db.session() as s:
        budget = quota.remaining_for_run(s, config, req["provider"]) if req["provider"] in quota.KNOWN else None
    if budget is not None and budget <= 0:
        raise ValidationError("The monthly API request limit for this provider is used up. Raise it in Settings → API quotas.")
    request_cap = req["max_requests"] if budget is None else min(req["max_requests"], budget)
    ctx.update(total=len(searches), done=0, message="Starting…")
    totals = {"requests": 0, "new": 0, "updated": 0, "found": 0, "skipped": 0, "failed": 0}
    stop_reason: Optional[str] = None
    for i, params in enumerate(searches):
        ctx.check_cancel()
        sig = signature(req["provider"], params, req["website_filter"])
        with db.session() as s:
            if not req["force"] and already_searched(s, sig):
                totals["skipped"] += 1
                ctx.update(done=i + 1, message=f"Skipped (already searched): {params.text_query()}")
                continue
            hist = SearchHistory(
                job_id=ctx.job_id, provider=req["provider"], signature=sig, query_text=params.text_query(),
                category=params.category, industry=req["industry"] or None, country=req["country"] or None,
                region=req["region"] or None, city=params.city or None,
                custom_location=params.custom_location or None, radius_m=req["radius_m"],
                keywords=req["keywords"] or None, website_filter=req["website_filter"],
                business_status_filter=req["business_status"], status="running")
            s.add(hist)
            s.flush()
            hist_id = hist.id
        ctx.update(message=f"Searching: {params.text_query()}")
        status, error, token, pages = "completed", None, None, 0
        counters = {"requests": 0, "new": 0, "updated": 0, "found": 0}
        try:
            while pages < provider.max_pages():
                if totals["requests"] + counters["requests"] >= request_cap:
                    status = "limit_reached"
                    stop_reason = (f"Stopped: reached your API quota ({request_cap} request(s) left this month)." if request_cap < req["max_requests"]
                                   else f"Stopped: reached your request limit ({req['max_requests']}).")
                    break
                ctx.check_cancel()
                page = provider.search_page(params, token)
                pages += 1
                counters["requests"] += page.requests_used
                with db.session() as s:  # one transaction per page
                    quota.record(s, req["provider"], page.requests_used)
                    for place in page.places:
                        if not _passes_filters(place, req):
                            continue
                        counters["found"] += 1
                        biz, created = upsert_place(
                            s, place, niche=params.category,
                            area=params.location_text(), default_country=req["country"])
                        counters["new" if created else "updated"] += 1
                        if not s.scalar(select(SearchResult.id).where(SearchResult.search_id == hist_id,
                                                                      SearchResult.business_id == biz.id)):
                            s.add(SearchResult(search_id=hist_id, business_id=biz.id, is_new=created))
                        if req["campaign_id"] and s.get(Campaign, req["campaign_id"]) and not s.scalar(
                                select(CampaignMember.id).where(CampaignMember.campaign_id == req["campaign_id"],
                                                                CampaignMember.lead_id == biz.lead.id)):
                            s.add(CampaignMember(campaign_id=req["campaign_id"], lead_id=biz.lead.id))
                token = page.next_token
                if not token:
                    break
                time.sleep(config.google_page_delay)
        except JobCancelled:
            status = "cancelled"
            raise
        except ProviderError as e:
            status, error = "failed", e.message
            totals["failed"] += 1
            log.warning("Search failed: %s", e.message)
            if not e.retryable and e.code in ("provider_rejected",):
                stop_reason = e.message   # auth/quota errors apply to every search: stop
        finally:
            with db.session() as s:
                h = s.get(SearchHistory, hist_id)
                h.status, h.error, h.pages, h.finished_at = status, (error or None), pages, utcnow()
                h.requests_used, h.results_found = counters["requests"], counters["found"]
                h.new_businesses, h.updated_businesses = counters["new"], counters["updated"]
        for k in ("requests", "new", "updated", "found"):
            totals[k] += counters[k]
        ctx.update(done=i + 1, result=dict(totals))
        if stop_reason:
            break
    msg = stop_reason or f"Done: {totals['new']} new, {totals['updated']} refreshed, {totals['skipped']} skipped."
    ctx.update(message=msg[:500], result=dict(totals))
    if stop_reason and totals["new"] + totals["updated"] == 0 and totals["failed"]:
        raise ProviderError(stop_reason)
    return totals
