"""Duplicate detection and merging.

Two businesses are *probable duplicates* when they share at least one strong signal:
  * the same phone number (compared on the last 9 digits so +1 214... equals (214)...),
  * the same email address,
  * the same website domain (social profiles and directory hosts are ignored),
  * the same normalised name in the same city.
The finder only suggests; merging is always an explicit user action.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Optional
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..errors import NotFound, ValidationError
from ..models import (Activity, Business, CampaignMember, ContactDetail, EnrichmentRun, FollowUpTask, Lead, SearchResult,
                      WebsiteAudit)
from ..util import utcnow
from .normalize import classify_website, digits, normalize_text
from .enrichment import mark

REASONS = {"phone": "same phone number", "email": "same email address", "domain": "same website", "name_city": "same name and city"}


def website_domain(url: Optional[str]) -> str:
    if not url or classify_website(url) != "has_website":
        return ""
    host = urlparse(url if "//" in url else "//" + url).netloc.lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def signals(name: str, city: str, website: str, phones: Iterable[str], emails: Iterable[str]) -> set:
    out = set()
    for p in phones:
        d = digits(p)
        if len(d) >= 7:
            out.add(("phone", d[-9:]))
    for e in emails:
        if e and "@" in e:
            out.add(("email", e.strip().lower()))
    dom = website_domain(website)
    if dom:
        out.add(("domain", dom))
    n = normalize_text(name)
    if n and city:
        out.add(("name_city", f"{n}|{normalize_text(city)}"))
    return out


def business_signals(b: Business) -> set:
    phones = [c.value for c in b.contacts if c.kind in ("phone", "intl_phone", "whatsapp")]
    emails = [c.value for c in b.contacts if c.kind == "email"]
    return signals(b.name, b.city or "", b.website or "", phones, emails)


def index_existing(session: Session) -> dict:
    """signal -> [lead_id,...] for every stored lead (used by the importer)."""
    idx: dict = defaultdict(list)
    rows = session.execute(select(Lead.id, Business).join(Business, Lead.business_id == Business.id).options(selectinload(Business.contacts))).all()
    for lead_id, b in rows:
        for sig in business_signals(b):
            idx[sig].append(lead_id)
    return idx


def find_groups(session: Session, limit: int = 100) -> list:
    """Cluster leads that share a strong signal (union-find). Returns groups of >= 2 leads."""
    rows = session.execute(select(Lead.id, Business).join(Business, Lead.business_id == Business.id).options(selectinload(Business.contacts))).all()
    parent: dict = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    by_sig: dict = defaultdict(list)
    info = {}
    for lead_id, b in rows:
        sigs = business_signals(b)
        info[lead_id] = (b, sigs)
        for sig in sigs:
            by_sig[sig].append(lead_id)
    for ids in by_sig.values():
        for other in ids[1:]:
            parent[find(other)] = find(ids[0])
    groups: dict = defaultdict(list)
    for lead_id in info:
        if lead_id in parent:
            groups[find(lead_id)].append(lead_id)
    out = []
    for ids in groups.values():
        if len(ids) < 2:
            continue
        reasons = sorted({REASONS[k] for sig, members in by_sig.items() if len(set(members) & set(ids)) >= 2 for k in [sig[0]]})
        out.append({"reasons": reasons, "leads": [
            {"id": i, "name": info[i][0].name, "city": info[i][0].city, "website": info[i][0].website,
             "phone": next((c.value for c in info[i][0].contacts if c.kind in ("phone", "intl_phone")), None),
             "data_source": info[i][0].data_source} for i in sorted(ids)]})
    out.sort(key=lambda g: -len(g["leads"]))
    return out[:limit]


def merge_leads(session: Session, keep_id: int, merge_ids: list) -> dict:
    """Merge ``merge_ids`` into ``keep_id``. Nothing is lost: contacts, interactions, follow-ups, audits, campaign
    memberships and tags are moved; empty fields on the kept record are filled; notes are appended."""
    merge_ids = [i for i in dict.fromkeys(merge_ids) if i != keep_id]
    if not merge_ids:
        raise ValidationError("Choose at least one other lead to merge.")
    keep = session.get(Lead, keep_id)
    if keep is None:
        raise NotFound("Lead to keep was not found.")
    others = session.scalars(select(Lead).where(Lead.id.in_(merge_ids))).all()
    if len(others) != len(merge_ids):
        raise NotFound("One of the leads to merge was not found.")
    kb = keep.business
    moved = {"contacts": 0, "activities": 0, "tasks": 0, "campaigns": 0, "audits": 0}
    for o in others:
        ob = o.business
        existing = {(c.kind, digits(c.value)[-9:] if c.kind in ("phone", "intl_phone", "whatsapp") else c.value.lower()) for c in kb.contacts}
        for c in list(ob.contacts):
            key = (c.kind, digits(c.value)[-9:] if c.kind in ("phone", "intl_phone", "whatsapp") else c.value.lower())
            if key in existing:
                continue
            ob.contacts.remove(c)
            kb.contacts.append(c)
            existing.add(key)
            moved["contacts"] += 1
        for field in ("address", "city", "region", "country", "website", "description", "industry", "category", "maps_url", "latitude", "longitude", "rating"):
            if not getattr(kb, field) and getattr(ob, field):
                setattr(kb, field, getattr(ob, field))
                if field in (ob.field_status or {}):
                    fs = dict(kb.field_status or {})
                    fs[field] = ob.field_status[field]
                    kb.field_status = fs
        kb.review_count = max(kb.review_count or 0, ob.review_count or 0)
        for a in list(o.activities):
            a.lead_id = keep.id
            moved["activities"] += 1
        for t in list(o.tasks):
            t.lead_id = keep.id
            moved["tasks"] += 1
        have = {m.campaign_id for m in keep.memberships}
        for m in list(o.memberships):
            if m.campaign_id in have:
                session.delete(m)
            else:
                m.lead_id = keep.id
                have.add(m.campaign_id)
                moved["campaigns"] += 1
        for au in list(ob.audits):
            au.business_id = kb.id
            moved["audits"] += 1
        for model in (EnrichmentRun,):
            for r in session.scalars(select(model).where(model.business_id == ob.id)):
                r.business_id = kb.id
        for r in session.scalars(select(SearchResult).where(SearchResult.business_id == ob.id)):
            dup = session.scalar(select(SearchResult.id).where(SearchResult.search_id == r.search_id, SearchResult.business_id == kb.id))
            session.delete(r) if dup else setattr(r, "business_id", kb.id)
        for tag in list(o.tags):
            if tag not in keep.tags:
                keep.tags.append(tag)
        if o.notes and o.notes.strip() and o.notes.strip() not in (keep.notes or ""):
            keep.notes = ((keep.notes or "").rstrip() + f"\n\n--- merged from \"{ob.name}\" ---\n" + o.notes.strip()).strip()
        order = ["low", "normal", "high", "urgent"]
        if order.index(o.priority) > order.index(keep.priority):
            keep.priority = o.priority
        keep.do_not_contact = keep.do_not_contact or o.do_not_contact
        if o.last_contacted_at and (not keep.last_contacted_at or o.last_contacted_at > keep.last_contacted_at):
            keep.last_contacted_at = o.last_contacted_at
        session.add(Activity(lead_id=keep.id, type="system", body=f"Merged duplicate lead “{ob.name}” into this lead."))
        session.flush()
        session.expire(o)
        session.expire(ob)
        session.delete(ob)      # cascades to the (now empty) lead
        session.flush()
    from .audits import set_web_presence
    from .scoring import rescore_lead
    session.expire(keep)
    session.refresh(kb)
    set_web_presence(kb)
    rescore_lead(session, keep)
    return {"kept": keep.id, "merged": len(others), "moved": moved}
