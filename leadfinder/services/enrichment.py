"""Lead enrichment from public sources, with explicit provenance.

Every fact is tagged with a state:
  verified       - published by the business or a cited provider (e.g. a mailto: link on its own site)
  inferred       - derived or low-certainty (e.g. a phone number in page text, an industry matched from the search
                   category). Inferred contacts are never offered for click-to-contact.
  user_provided  - typed in by the user
  unavailable    - we looked in the sources listed and found nothing
We never guess or construct contact details (no "info@domain" patterns, no scraping of personal profiles).

Compliance: the business's own site is fetched with an identifying User-Agent, robots.txt is honoured, only the
home page and at most one contact/about page are requested, and email collection can be disabled
(ENRICH_COLLECT_EMAILS=false). Leads can be flagged do-not-contact.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Optional
from urllib.parse import urlparse

import requests
from sqlalchemy.orm import Session

from ..config import Config
from ..db import Database
from ..errors import ValidationError
from ..jobs import JobContext
from ..models import Business, ContactDetail, EnrichmentRun, SOCIAL_KINDS
from ..util import iso, utcnow
from .normalize import digits, safe_http_url
from .scoring import rescore_lead
from .webfetch import HtmlFacts, RobotsChecker, UnsafeURL, assert_public_url, fetch, parse_html, social_kind

log = logging.getLogger(__name__)
CONTACT_HINT = re.compile(r"contact|about|reach|get-in-touch|kontakt|contacto|impressum|support", re.I)


# ------------------------------------------------------------------ field status helpers
def mark(business: Business, field: str, state: str, source: str, url: str = "") -> None:
    fs = dict(business.field_status or {})
    fs[field] = {"state": state, "source": source, "url": url, "at": iso(utcnow())}
    business.field_status = fs        # reassign so SQLAlchemy sees the JSON change


def get_status(business: Business, field: str) -> Optional[dict]:
    return (business.field_status or {}).get(field)


def add_contact(business: Business, kind: str, value: str, *, state: str, source: str, source_url: str = "") -> Optional[ContactDetail]:
    """Add a contact unless it exists; upgrade an inferred one to verified when confirmed."""
    value = (value or "").strip()
    if not value or (kind in ("phone", "intl_phone", "whatsapp") and sum(ch.isdigit() for ch in value) < 5):
        return None
    norm = (lambda v: digits(v)[-9:]) if kind in ("phone", "intl_phone", "whatsapp") else (lambda v: v.lower().rstrip("/"))
    for c in business.contacts:
        same_family = (c.kind == kind) or (kind in ("phone", "intl_phone") and c.kind in ("phone", "intl_phone"))
        if same_family and norm(c.value) == norm(value):
            if c.state == "inferred" and state == "verified":
                c.state, c.source, c.source_url, c.verified_at = "verified", source, source_url or c.source_url, utcnow()
            elif state == "verified" and c.state == "verified":
                c.verified_at = utcnow()
            return c
    c = ContactDetail(kind=kind, value=value, state=state, source=source, source_url=source_url or None,
                      verified_at=utcnow() if state == "verified" else None)
    business.contacts.append(c)    # append (not business=...) so the save-update cascade adds it to the session
    return c


def absorb_emails_from_page(business: Business, facts: HtmlFacts, url: str, config: Config) -> int:
    """Called by the audit as well: an email the business publishes on its own site is verified."""
    if not config.enrich_collect_emails:
        return 0
    from sqlalchemy.orm import object_session
    n = 0
    sess = object_session(business)
    ctx = sess.no_autoflush if sess is not None else None
    if ctx:
        ctx.__enter__()
    try:
        for e in facts.emails()[:3]:
            before = len(business.contacts)
            add_contact(business, "email", e, state="verified", source="business website", source_url=url)
            n += len(business.contacts) - before
    finally:
        if ctx:
            ctx.__exit__(None, None, None)
    return n


# ------------------------------------------------------------------ main entry
def enrich_business(session: Session, business: Business, config: Config, *, session_http=None,
                    check_url: Callable = assert_public_url) -> EnrichmentRun:
    now = utcnow()
    sources, notes, found = [], [], {"emails": 0, "social": 0, "phones": 0}
    checked_site, skip_reason = False, None

    # 1) provider-supplied facts: record provenance (already stored by ingest)
    src = business.data_source or "provider"
    for field, present in (("name", bool(business.name)), ("address", bool(business.address)), ("website", bool(business.website)),
                           ("phone", any(c.kind in ("phone", "intl_phone") for c in business.contacts))):
        if present and not get_status(business, field):
            mark(business, field, "verified", src)
    sources.append({"source": src, "url": business.maps_url, "result": "provider record"})

    # a social page listed as "website" is itself a public profile
    if business.website_status == "social_only" and business.website:
        kind = social_kind(business.website)
        if kind:
            add_contact(business, kind, business.website, state="verified", source=src, source_url=business.website)
            found["social"] += 1

    # 2) the business's own website (home page + at most one contact/about page)
    site = safe_http_url(business.website) if business.website_status == "has_website" else ""
    description = None
    if site:
        def f(u, **kw):
            return fetch(u, timeout=config.enrich_timeout, max_bytes=config.audit_max_bytes, session=session_http, check_url=check_url, **kw)
        robots = RobotsChecker(lambda u: fetch(u, timeout=5, max_bytes=100_000, session=session_http, check_url=check_url))
        pages: list = []
        try:
            if not robots.allowed(site):
                notes.append("robots.txt disallows automated access to this website, so its pages were not read.")
                skip_reason = "website blocks automated access (robots.txt)"
                sources.append({"source": "business website", "url": site, "result": "blocked by robots.txt"})
            else:
                home = f(site)
                checked_site = True
                if home.status >= 400:
                    notes.append(f"The website returned HTTP {home.status}; nothing could be read from it.")
                    sources.append({"source": "business website", "url": site, "result": f"HTTP {home.status}"})
                else:
                    facts = parse_html(home.text)
                    pages.append((home.final_url, facts))
                    sources.append({"source": "business website", "url": home.final_url, "result": "read"})
                    contact = next((u for u, t, internal in facts.internal_links(home.final_url)
                                    if internal and (CONTACT_HINT.search(t) or CONTACT_HINT.search(urlparse(u).path))), None)
                    if contact and contact != home.final_url and robots.allowed(contact):
                        try:
                            cp = f(contact)
                            if cp.status < 400:
                                pages.append((cp.final_url, parse_html(cp.text)))
                                sources.append({"source": "business website", "url": cp.final_url, "result": "read"})
                        except (UnsafeURL, requests.RequestException):
                            notes.append("The contact page could not be read.")
        except UnsafeURL as e:
            notes.append(f"Website skipped: {e}")
        except requests.Timeout:
            notes.append("The website timed out.")
        except requests.RequestException as e:
            notes.append(f"The website could not be reached ({type(e).__name__}).")

        for url, facts in pages:
            if config.enrich_collect_emails:
                for e in facts.emails()[:3]:
                    if add_contact(business, "email", e, state="verified", source="business website", source_url=url):
                        found["emails"] += 1
            for kind, link in facts.social_links().items():
                if add_contact(business, kind, link, state="verified", source="business website", source_url=url):
                    found["social"] += 1
            for tel in facts.tel_links[:3]:
                if sum(c.isdigit() for c in tel) >= 7 and add_contact(business, "phone", tel, state="verified", source="business website", source_url=url):
                    found["phones"] += 1
            have = {digits(c.value) for c in business.contacts if c.kind in ("phone", "intl_phone")}
            for tel in facts.text_phones()[:2]:
                if digits(tel) not in have and not have:      # only if we hold no number at all; always "inferred"
                    add_contact(business, "phone", tel, state="inferred", source="text on business website", source_url=url)
            if not description:
                d = facts.meta_description or facts.og_description
                if d and len(d) >= 20:
                    description = (d[:500], url)
        if description:
            business.description = description[0]
            mark(business, "description", "verified", "business website", description[1])
    elif business.description and not get_status(business, "description"):
        mark(business, "description", "verified", src)

    # provider-supplied description / public email / socials (e.g. OpenStreetMap) are already stored by ingest

    # 3) industry: provider label is verified; matching the search category is only inferred
    if not business.industry and business.category:
        business.industry = business.category
        mark(business, "industry", "inferred", "matched from the search category you used")
    elif business.industry and not get_status(business, "industry"):
        mark(business, "industry", "verified", src)

    # 4) record what we could not find - "unavailable" is a result, not a failure
    kinds = {c.kind for c in business.contacts if c.state in ("verified", "user_provided")}
    where = "checked the business website" if checked_site else ("no website to check" if not site else (skip_reason or "website not readable"))
    presence = {"email": "email" in kinds, "social": bool(kinds & set(SOCIAL_KINDS)),
                "phone": bool(kinds & {"phone", "intl_phone"}), "description": bool(business.description)}
    for field, present in presence.items():
        st = get_status(business, field)
        if not present:
            mark(business, field, "unavailable", where)
        elif st is None or st["state"] == "unavailable":
            mark(business, field, "verified", src if field == "description" else "see contact details")

    business.enriched_at = now
    if found["emails"] or found["social"] or found["phones"] or checked_site or business.website_status != "has_website":
        business.last_verified_at = now
    run = EnrichmentRun(business=business, status="completed", sources=sources, found=found, notes=notes)
    session.add(run)
    session.flush()
    if business.lead:
        rescore_lead(session, business.lead)
    return run


def run_enrich_job(db: Database, config: Config, ctx: JobContext, payload: dict, **kw) -> dict:
    ids = payload["business_ids"]
    ctx.update(total=len(ids), done=0, message="Enriching leads…")
    totals = {"enriched": 0, "emails": 0, "social": 0, "blocked_or_failed": 0}
    for i, bid in enumerate(ids):
        ctx.check_cancel()
        with db.session() as s:
            b = s.get(Business, bid)
            if b:
                run = enrich_business(s, b, config, **kw)
                totals["enriched"] += 1
                totals["emails"] += run.found.get("emails", 0)
                totals["social"] += run.found.get("social", 0)
                totals["blocked_or_failed"] += 1 if run.notes else 0
        ctx.update(done=i + 1, message=f"Enriched {i + 1} of {len(ids)}")
    return totals
