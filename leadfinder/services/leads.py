"""Lead queries, serialisation and CRM mutations."""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import and_, asc, case, desc, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..errors import Conflict, NotFound, ValidationError
from ..models import (ACTIVITY_TYPES, CHANNELS, CONTACT_KINDS, OUTCOMES, PRIORITIES, SOCIAL_KINDS, WEB_PRESENCE,
                      WEBSITE_STATUSES, Activity, Business, CampaignMember, ContactDetail, FollowUpTask, Lead, Tag)
from ..util import iso, utcnow
from ..validation import escape_like, get_bool, get_choice, get_datetime, get_int, get_str
from . import pipeline
from .audits import CLASSIFICATION_LABELS, set_web_presence
from .enrichment import mark
from .normalize import EMAIL_RE, classify_website, digits, safe_http_url, whatsapp_link
from .scoring import rescore_lead
from .webfetch import social_kind

PRIORITY_ORDER = case({"urgent": 4, "high": 3, "normal": 2, "low": 1}, value=Lead.priority, else_=0)
SORTS = {
    "score": Lead.score, "name": Business.name, "reviews": Business.review_count, "rating": Business.rating,
    "created": Lead.created_at, "updated": Lead.updated_at, "status": Lead.status, "city": Business.city,
    "priority": PRIORITY_ORDER, "last_contacted": Lead.last_contacted_at, "verified": Business.last_verified_at,
}
USABLE = ("verified", "user_provided")   # states allowed for click-to-contact


def serialize_contact(c: ContactDetail) -> dict:
    return {"id": c.id, "kind": c.kind, "value": c.value, "label": c.label, "source": c.source, "state": c.state,
            "source_url": c.source_url, "verified_at": iso(c.verified_at),
            "contactable": c.state in USABLE and c.kind in ("phone", "intl_phone", "email", "whatsapp")}


def serialize_lead(lead: Lead, *, detail: bool = False, stages: Optional[dict] = None) -> dict:
    b = lead.business
    usable = [c for c in b.contacts if c.state in USABLE]
    first = lambda *kinds: next((c.value for c in usable if c.kind in kinds), "")   # noqa: E731
    phone, intl, email = first("phone"), first("intl_phone"), first("email")
    latest = b.audits[0] if b.audits else None
    st = (stages or {}).get(lead.status) or {}
    sb = lead.score_breakdown or {}
    d = {
        "id": lead.id, "business_id": b.id, "name": b.name, "category": b.category, "industry": b.industry,
        "niche": lead.niche, "area": lead.area, "address": b.address, "city": b.city, "region": b.region,
        "country": b.country, "phone": phone or intl, "intl_phone": intl, "email": email,
        "website": b.website or "", "website_status": b.website_status, "web_presence": b.web_presence,
        "web_presence_label": CLASSIFICATION_LABELS.get(b.web_presence, b.web_presence),
        "rating": b.rating, "review_count": b.review_count, "maps_url": b.maps_url or "",
        "whatsapp_url": whatsapp_link(intl) if intl else "", "business_status": b.business_status,
        "status": lead.status, "status_name": st.get("name", lead.status), "status_color": st.get("color", "slate"),
        "status_kind": st.get("kind", "open"), "priority": lead.priority, "do_not_contact": lead.do_not_contact,
        "tags": [t.name for t in lead.tags], "notes": lead.notes, "score": lead.score,
        "opportunity_category": sb.get("category"), "opportunity_label": sb.get("category_label"),
        "confidence": (sb.get("confidence") or {}).get("level"),
        "campaigns": [{"id": m.campaign_id, "name": m.campaign.name, "state": m.state} for m in lead.memberships],
        "last_contacted_at": iso(lead.last_contacted_at), "created_at": iso(lead.created_at), "updated_at": iso(lead.updated_at),
        "last_verified_at": iso(b.last_verified_at), "data_source": b.data_source,
        "audit_score": latest.quality_score if latest else None,
    }
    if detail:
        d["description"] = b.description
        d["field_status"] = b.field_status or {}
        d["enriched_at"] = iso(b.enriched_at)
        d["score_detail"] = sb
        d["contacts"] = [serialize_contact(c) for c in b.contacts]
        d["activities"] = [serialize_activity(a) for a in lead.activities[:200]]
        d["tasks"] = [serialize_task(t) for t in lead.tasks]
        d["latest_audit"] = serialize_audit(latest) if latest else None
        d["audit_history"] = [{"id": a.id, "created_at": iso(a.created_at), "classification": a.classification,
                               "quality_score": a.quality_score, "engine_version": a.engine_version} for a in b.audits[:20]]
        d["enrichment_runs"] = [{"id": r.id, "created_at": iso(r.created_at), "sources": r.sources, "found": r.found, "notes": r.notes}
                                for r in b.enrichment_runs[:5]]
        d["workflow"] = workflow(lead)
    return d


def workflow(lead: Lead) -> list:
    """Checklist that mirrors the intended process so the next step is always visible."""
    b = lead.business
    open_tasks = [t for t in lead.tasks if t.completed_at is None]
    return [
        {"key": "enrich", "label": "Enrich contact details", "done": b.enriched_at is not None},
        {"key": "audit", "label": "Audit website", "done": bool(b.audits) or b.website_status != "has_website",
         "note": "No website of its own" if b.website_status != "has_website" else None},
        {"key": "score", "label": "Review opportunity score", "done": lead.score is not None},
        {"key": "qualify", "label": "Qualify the lead", "done": lead.status != "new"},
        {"key": "campaign", "label": "Add to a campaign", "done": bool(lead.memberships)},
        {"key": "contact", "label": "Make first contact", "done": lead.last_contacted_at is not None},
        {"key": "followup", "label": "Schedule a follow-up", "done": bool(open_tasks) or any(t.completed_at for t in lead.tasks)},
    ]


def serialize_activity(a: Activity) -> dict:
    return {"id": a.id, "type": a.type, "outcome": a.outcome, "body": a.body, "created_at": iso(a.created_at),
            "campaign_id": a.campaign_id, "campaign_name": a.campaign.name if a.campaign else None}


def serialize_task(t: FollowUpTask, with_lead: bool = False) -> dict:
    now = utcnow()
    d = {"id": t.id, "lead_id": t.lead_id, "title": t.title, "notes": t.notes, "priority": t.priority,
         "due_at": iso(t.due_at), "remind_at": iso(t.remind_at), "completed_at": iso(t.completed_at),
         "completion_note": t.completion_note, "campaign_id": t.campaign_id,
         "campaign_name": t.campaign.name if t.campaign else None,
         "overdue": t.completed_at is None and t.due_at < now,
         "reminder_due": bool(t.completed_at is None and t.remind_at and t.remind_at <= now and not t.reminder_dismissed_at)}
    if with_lead:
        d["lead_name"] = t.lead.business.name
    return d


def serialize_audit(a, with_business: bool = False) -> dict:
    d = {"id": a.id, "business_id": a.business_id, "url": a.url, "final_url": a.final_url, "status_code": a.status_code,
         "response_ms": a.response_ms, "is_https": a.is_https, "title": a.title, "meta_description": a.meta_description,
         "checks": a.checks or {}, "issues": a.issues or [], "quality_score": a.quality_score,
         "category_scores": a.category_scores or {}, "classification": a.classification,
         "classification_label": CLASSIFICATION_LABELS.get(a.classification or "", a.classification),
         "ssl": a.ssl, "link_check": a.link_check, "psi": a.psi, "engine_version": a.engine_version,
         "error": a.error, "created_at": iso(a.created_at)}
    if with_business:
        d["business_name"] = a.business.name
        d["lead_id"] = a.business.lead.id if a.business.lead else None
    return d


# ------------------------------------------------------------------ querying
def _base_query():
    return (select(Lead).join(Business, Lead.business_id == Business.id)
            .options(joinedload(Lead.business).selectinload(Business.contacts),
                     joinedload(Lead.business).selectinload(Business.audits),
                     selectinload(Lead.tags), selectinload(Lead.memberships).joinedload(CampaignMember.campaign)))


def filtered_query(session: Session, args):
    q = _base_query()
    conds = []
    ws = get_choice(args, "website_status", WEBSITE_STATUSES + ["all", "missing"], default="all")
    if ws == "missing":
        conds.append(Business.website_status.in_(["no_website", "social_only"]))
    elif ws != "all":
        conds.append(Business.website_status == ws)
    wp = get_choice(args, "web_presence", WEB_PRESENCE + ["all"], default="all")
    if wp != "all":
        conds.append(Business.web_presence == wp)
    st = get_str(args, "status")
    if st and st != "all":
        if st not in pipeline.keys(session):
            raise ValidationError("'status' is not a known pipeline stage.", details={"status": "invalid choice"})
        conds.append(Lead.status == st)
    pr = get_choice(args, "priority", PRIORITIES + ["all"], default="all")
    if pr != "all":
        conds.append(Lead.priority == pr)
    cid = get_str(args, "campaign_id")
    if cid == "none":
        conds.append(~Lead.memberships.any())
    elif cid:
        conds.append(Lead.memberships.any(CampaignMember.campaign_id == get_int(args, "campaign_id", min_value=1)))
    tag = get_str(args, "tag", max_len=40)
    if tag:
        conds.append(Lead.tags.any(func.lower(Tag.name) == tag.lower()))
    if str(args.get("with_phone", "")).lower() in ("1", "true"):
        conds.append(Business.contacts.any(and_(ContactDetail.kind.in_(["phone", "intl_phone"]), ContactDetail.state.in_(USABLE))))
    if str(args.get("with_email", "")).lower() in ("1", "true"):
        conds.append(Business.contacts.any(and_(ContactDetail.kind == "email", ContactDetail.state.in_(USABLE))))
    minr = get_int(args, "min_reviews", min_value=0, default=0)
    if minr:
        conds.append(Business.review_count >= minr)
    mins = get_int(args, "min_score", min_value=0, max_value=100, default=0)
    if mins:
        conds.append(Lead.score >= mins)
    for key, col in (("country", Business.country), ("city", Business.city), ("niche", Lead.niche), ("industry", Business.industry)):
        v = get_str(args, key)
        if v:
            conds.append(func.lower(col) == v.lower())
    text = get_str(args, "q", max_len=100)
    if text:
        like = f"%{escape_like(text.lower())}%"
        conds.append(or_(*(func.lower(c).like(like, escape="\\") for c in (Business.name, Business.address, Lead.niche, Lead.notes))))
    ids = get_str(args, "ids", max_len=20000)
    if ids:
        try:
            conds.append(Lead.id.in_([int(x) for x in ids.split(",") if x]))
        except ValueError:
            raise ValidationError("'ids' must be a comma-separated list of numbers.") from None
    if conds:
        q = q.where(and_(*conds))
    sort = get_choice(args, "sort", list(SORTS), default="score")
    direction = get_choice(args, "dir", ["asc", "desc"], default="desc")
    return q.order_by((asc if direction == "asc" else desc)(SORTS[sort]).nulls_last(), Lead.id)


def stage_map(session: Session) -> dict:
    return {s["key"]: s for s in pipeline.list_stages(session)}


def list_leads(session: Session, args, *, paginate=True) -> dict:
    q = filtered_query(session, args)
    total = session.scalar(select(func.count()).select_from(q.order_by(None).with_only_columns(Lead.id).subquery()))
    page = per_page = None
    if paginate:
        per_page = get_int(args, "per_page", default=25, min_value=1, max_value=200)
        page = get_int(args, "page", default=1, min_value=1)
        q = q.limit(per_page).offset((page - 1) * per_page)
    stages = stage_map(session)
    leads = session.scalars(q).unique().all()
    return {"items": [serialize_lead(l, stages=stages) for l in leads], "total": total, "page": page, "per_page": per_page}


def get_lead(session: Session, lead_id: int) -> Lead:
    lead = session.get(Lead, lead_id)
    if not lead:
        raise NotFound("Lead not found.")
    return lead


def detail(session: Session, lead: Lead) -> dict:
    return serialize_lead(lead, detail=True, stages=stage_map(session))


# ------------------------------------------------------------------ mutations
def add_activity(session: Session, lead: Lead, type_: str, body: str, *, outcome=None, campaign_id=None) -> Activity:
    a = Activity(lead=lead, type=type_, body=body, outcome=outcome, campaign_id=campaign_id)
    session.add(a)
    if type_ in CHANNELS and type_ != "other":
        lead.last_contacted_at = utcnow()
    return a


def _set_tags(session: Session, lead: Lead, names) -> None:
    if not isinstance(names, list):
        raise ValidationError("'tags' must be a list of strings.")
    clean = []
    for n in names:
        n = re.sub(r"\s+", " ", str(n)).strip().lower()
        if n and len(n) <= 40 and n not in clean:
            clean.append(n)
    if len(clean) > 20:
        raise ValidationError("A lead can have at most 20 tags.")
    tags = []
    for n in clean:
        t = session.scalar(select(Tag).where(func.lower(Tag.name) == n))
        tags.append(t or Tag(name=n))
    lead.tags = tags


def edit_business(session: Session, lead: Lead, data: dict) -> None:
    """Manual edits of business facts. Edited fields are recorded as user_provided."""
    b = lead.business
    if "name" in data:
        b.name = get_str(data, "name", required=True, max_len=300)
        mark(b, "name", "user_provided", "edited by user")
    for f in ("address", "city", "region", "country", "industry"):
        if f in data:
            setattr(b, f, get_str(data, f, max_len=500 if f == "address" else 120) or None)
            mark(b, f, "user_provided", "edited by user")
    if "description" in data:
        b.description = get_str(data, "description", max_len=2000) or None
        mark(b, "description", "user_provided", "edited by user")
    if "website" in data:
        w = get_str(data, "website", max_len=1000)
        if w and not re.match(r"^https?://", w, re.I):
            w = "https://" + w
        if w and not safe_http_url(w):
            raise ValidationError("Enter a valid website address.", details={"website": "invalid URL"})
        b.website = w or None
        b.website_status = classify_website(w)
        mark(b, "website", "user_provided", "edited by user")
        set_web_presence(b)
    if "phone" in data:
        p = get_str(data, "phone", max_len=50)
        if p:
            if sum(ch.isdigit() for ch in p) < 5:
                raise ValidationError("Enter a valid phone number.", details={"phone": "invalid phone"})
            from .enrichment import add_contact
            add_contact(b, "phone", p, state="user_provided", source="edited by user")
            mark(b, "phone", "user_provided", "edited by user")


def update_lead(session: Session, lead: Lead, data: dict) -> Lead:
    if "status" in data:
        keys = pipeline.keys(session)
        new = get_choice(data, "status", keys, required=True)
        if new != lead.status:
            names = {s["key"]: s["name"] for s in pipeline.list_stages(session)}
            add_activity(session, lead, "status_change", f"Status: {names.get(lead.status, lead.status)} → {names[new]}")
            lead.status = new
    if "notes" in data:
        lead.notes = get_str(data, "notes", max_len=10000)
    if "priority" in data:
        lead.priority = get_choice(data, "priority", PRIORITIES, required=True)
    if "do_not_contact" in data:
        flag = get_bool(data, "do_not_contact")
        if flag != lead.do_not_contact:
            lead.do_not_contact = flag
            add_activity(session, lead, "system", "Marked as do-not-contact." if flag else "Do-not-contact flag removed.")
    if "tags" in data:
        _set_tags(session, lead, data["tags"])
    edit_business(session, lead, data)
    session.flush()
    session.refresh(lead.business)
    rescore_lead(session, lead)
    return lead


def bulk_update(session: Session, ids: list, data: dict) -> int:
    leads = session.scalars(select(Lead).where(Lead.id.in_(ids))).all()
    add_tags = data.get("add_tags")
    for l in leads:
        patch = {k: v for k, v in data.items() if k in ("status", "priority")}
        if patch:
            update_lead(session, l, patch)
        if add_tags:
            _set_tags(session, l, [t.name for t in l.tags] + list(add_tags))
    return len(leads)


def bulk_delete(session: Session, ids: list) -> int:
    n = 0
    for lead in session.scalars(select(Lead).where(Lead.id.in_(ids))).all():
        session.delete(lead.business)  # cascades to lead, contacts, audits, activities, tasks, memberships
        n += 1
    return n


def create_activity(session: Session, lead: Lead, data: dict) -> Activity:
    from . import campaigns
    type_ = get_choice(data, "type", [t for t in ACTIVITY_TYPES if t not in ("status_change", "system")], default="note")
    outcome = get_choice(data, "outcome", OUTCOMES, default=None)
    body = get_str(data, "body", max_len=5000)
    if not body and not outcome:
        raise ValidationError("Describe the interaction or choose an outcome.", details={"body": "required"})
    body = body or f"{type_.title()}: {outcome.replace('_', ' ')}"
    cid = get_int(data, "campaign_id", min_value=1)
    a = add_activity(session, lead, type_, body, outcome=outcome, campaign_id=cid)
    if cid:
        campaigns.record_outreach(session, lead, cid, type_, outcome)
    return a


def create_task(session: Session, lead: Lead, data: dict) -> FollowUpTask:
    due = get_datetime(data, "due_at", required=True)
    remind = get_datetime(data, "remind_at")
    if remind and remind > due:
        raise ValidationError("The reminder must be before the due date.", details={"remind_at": "after due date"})
    cid = get_int(data, "campaign_id", min_value=1)
    if cid:
        from ..models import Campaign
        if not session.get(Campaign, cid):
            raise ValidationError("Campaign does not exist.", details={"campaign_id": "unknown"})
    t = FollowUpTask(lead=lead, title=get_str(data, "title", required=True, max_len=255), due_at=due, remind_at=remind,
                     notes=get_str(data, "notes", max_len=2000) or None, campaign_id=cid,
                     priority=get_choice(data, "priority", PRIORITIES, default="normal"))
    session.add(t)
    return t


def add_contact(session: Session, lead: Lead, data: dict) -> ContactDetail:
    kind = get_choice(data, "kind", ["email", "phone", "whatsapp"] + SOCIAL_KINDS, required=True)
    value = get_str(data, "value", required=True, max_len=255)
    if kind == "email" and not EMAIL_RE.match(value):
        raise ValidationError("Enter a valid email address.", details={"value": "invalid email"})
    if kind in ("phone", "whatsapp") and sum(ch.isdigit() for ch in value) < 5:
        raise ValidationError("Enter a valid phone number.", details={"value": "invalid phone"})
    if kind in SOCIAL_KINDS:
        if not safe_http_url(value) or social_kind(value) != kind:
            raise ValidationError(f"Enter a full {kind} profile URL.", details={"value": "invalid profile URL"})
    norm = (lambda v: digits(v)[-9:]) if kind in ("phone", "whatsapp") else (lambda v: v.lower().rstrip("/"))
    if any(c.kind == kind and norm(c.value) == norm(value) for c in lead.business.contacts):
        raise Conflict("That contact already exists.")
    c = ContactDetail(business=lead.business, kind=kind, value=value, label=get_str(data, "label", max_len=80) or None,
                      source="added by user", state="user_provided")
    session.add(c)
    session.flush()
    session.refresh(lead.business)
    rescore_lead(session, lead)
    return c


def delete_contact(session: Session, lead: Lead, contact_id: int) -> None:
    c = session.get(ContactDetail, contact_id)
    if not c or c.business_id != lead.business_id:
        raise NotFound("Contact not found.")
    session.delete(c)
    session.flush()
    session.refresh(lead.business)
    rescore_lead(session, lead)


EXPORT_COLUMNS = ["name", "industry", "category", "niche", "area", "city", "region", "country", "phone", "email", "website",
                  "website_status", "web_presence_label", "rating", "review_count", "score", "opportunity_label", "confidence",
                  "priority", "status_name", "tags", "campaign_names", "address", "maps_url", "data_source", "last_verified_at", "notes"]


def export_row(l: dict) -> dict:
    r = dict(l)
    r["tags"] = ", ".join(l["tags"])
    r["campaign_names"] = ", ".join(c["name"] for c in l["campaigns"])
    return r


def csv_safe(v):
    """Neutralise spreadsheet formula injection."""
    if isinstance(v, str) and v and v[0] in "=+-@\t\r":
        return "'" + v
    return v
