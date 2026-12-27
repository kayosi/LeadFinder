"""Turn provider results into Business/Lead/Contact rows without creating duplicates."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Business, Lead
from ..providers.base import PlaceResult
from ..util import utcnow
from .normalize import classify_website, dedupe_key, safe_http_url
from . import pipeline
from .audits import set_web_presence
from .enrichment import add_contact, mark
from .scoring import rescore_lead


def _parse_address(addr: str) -> dict:
    """Best-effort fallback when the provider gives no structured address."""
    parts = [p.strip() for p in (addr or "").split(",") if p.strip()]
    if len(parts) >= 3:
        return {"city": parts[-3] if len(parts) >= 3 else "", "country": parts[-1]}
    return {}


def find_existing(session: Session, place: PlaceResult, key: str) -> Optional[Business]:
    b = session.scalar(select(Business).where(Business.provider == place.provider,
                                              Business.provider_place_id == place.place_id))
    if b is None and key.strip("|"):
        b = session.scalar(select(Business).where(Business.dedupe_key == key).order_by(Business.id))
    return b


def upsert_place(session: Session, place: PlaceResult, *, niche: str = "", area: str = "",
                 default_country: str = "") -> tuple[Business, bool]:
    """Insert or refresh a business. Returns (business, created). Never touches CRM fields on refresh."""
    website = safe_http_url(place.website) or ""
    key = dedupe_key(place.name, place.phone or place.intl_phone, place.address)
    parts = {**_parse_address(place.address), **{k: v for k, v in place.address_parts.items() if v}}
    now = utcnow()
    business = find_existing(session, place, key)
    created = business is None
    if created:
        business = Business(provider=place.provider, provider_place_id=place.place_id,
                            name=place.name or "(unnamed)", first_seen_at=now,
                            data_source=place.source_label or place.provider)
        session.add(business)
    # Refresh provider-owned fields (rating, website, phone etc. go stale otherwise).
    business.name = place.name or business.name
    business.dedupe_key = key
    business.address = place.address or business.address
    business.city = parts.get("city") or business.city
    business.region = parts.get("region") or business.region
    business.country = parts.get("country") or business.country or default_country or None
    business.latitude = place.latitude if place.latitude is not None else business.latitude
    business.longitude = place.longitude if place.longitude is not None else business.longitude
    business.website = website or None
    business.website_status = classify_website(website)
    business.rating = place.rating
    business.review_count = max(place.review_count or 0, 0)
    business.maps_url = safe_http_url(place.maps_url) or business.maps_url
    business.business_status = place.business_status or "OPERATIONAL"
    business.category = business.category or niche or None
    business.last_seen_at = now
    session.flush()
    src = business.data_source or place.provider
    src_url = business.maps_url or ""
    add_contact(business, "phone", place.phone, state="verified", source=src, source_url=src_url)
    add_contact(business, "intl_phone", place.intl_phone, state="verified", source=src, source_url=src_url)
    for e in place.emails:
        add_contact(business, "email", e, state="verified", source=src, source_url=src_url)
    for kind, url in place.socials.items():
        add_contact(business, kind, safe_http_url(url), state="verified", source=src, source_url=src_url)
    if place.description and not business.description:
        business.description = place.description[:500]
        mark(business, "description", "verified", src, src_url)
    if place.industry and not business.industry:
        business.industry = place.industry[:120]
        mark(business, "industry", "verified", src, src_url)
    for field, present in (("name", True), ("address", bool(place.address)), ("website", bool(website)),
                           ("phone", bool(place.phone or place.intl_phone))):
        if present:
            mark(business, field, "verified", src, src_url)
    business.last_verified_at = now
    if business.lead is None:
        lead = Lead(business=business, niche=niche or None, area=area or None, status=pipeline.default_key(session))
        session.add(lead)
    session.flush()
    session.refresh(business)
    set_web_presence(business)
    rescore_lead(session, business.lead)
    return business, created
