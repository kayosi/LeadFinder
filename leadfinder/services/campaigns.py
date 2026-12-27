"""Campaigns: target definition, membership, manual-outreach tracking and conversion tracking.

LeadFinder never sends messages. Outreach is done by the user (phone, email client, WhatsApp chat) and then
recorded here, which is what moves a lead through not_contacted -> contacted -> responded -> converted.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import Conflict, NotFound, ValidationError
from ..models import (CAMPAIGN_STATUSES, CHANNELS, MEMBER_STATES, OUTCOMES, POSITIVE_RESPONSE_OUTCOMES, Activity, Campaign,
                      CampaignMember, FollowUpTask, Lead)
from ..util import iso, utcnow
from ..validation import get_choice, get_str
from . import pipeline
from ..models import PipelineStage

OUTREACH_TYPES = [c for c in CHANNELS if c not in ("other",)]


def _str_list(data: dict, key: str, max_items: int = 30) -> list:
    v = data.get(key) or []
    if isinstance(v, str):
        v = v.replace("\n", ",").split(",")
    if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
        raise ValidationError(f"'{key}' must be a list of strings.", details={key: "invalid"})
    out = []
    for x in v:
        x = x.strip()
        if x and x.lower() not in [o.lower() for o in out]:
            if len(x) > 120:
                raise ValidationError(f"An item in '{key}' is too long.")
            out.append(x)
    if len(out) > max_items:
        raise ValidationError(f"Too many items in '{key}' (max {max_items}).")
    return out


def stats(session: Session, cid: int) -> dict:
    by_state = dict(session.execute(select(CampaignMember.state, func.count()).where(CampaignMember.campaign_id == cid)
                                    .group_by(CampaignMember.state)).all())
    total = sum(by_state.values())
    attempts = session.scalar(select(func.coalesce(func.sum(CampaignMember.attempts), 0)).where(CampaignMember.campaign_id == cid)) or 0
    contacted = total - by_state.get("not_contacted", 0)
    responded = by_state.get("responded", 0) + by_state.get("converted", 0) + by_state.get("declined", 0)
    converted = by_state.get("converted", 0)
    pct = lambda n, d: round(100 * n / d, 1) if d else 0.0   # noqa: E731
    open_tasks = session.scalar(select(func.count(FollowUpTask.id)).where(FollowUpTask.campaign_id == cid, FollowUpTask.completed_at.is_(None))) or 0
    return {"lead_count": total, "by_state": by_state, "attempts": int(attempts), "contacted": contacted, "responded": responded,
            "converted": converted, "contact_rate": pct(contacted, total), "response_rate": pct(responded, contacted),
            "conversion_rate": pct(converted, total), "open_followups": open_tasks,
            "progress_pct": pct(contacted, total)}


def serialize(session: Session, c: Campaign) -> dict:
    return {"id": c.id, "name": c.name, "description": c.description or "", "status": c.status,
            "target_industries": c.target_industries or [], "target_locations": c.target_locations or [],
            "created_at": iso(c.created_at), **stats(session, c.id)}


def list_campaigns(session: Session) -> list:
    return [serialize(session, c) for c in session.scalars(select(Campaign).order_by(Campaign.created_at.desc()))]


def get(session: Session, cid: int) -> Campaign:
    c = session.get(Campaign, cid)
    if not c:
        raise NotFound("Campaign not found.")
    return c


def _unique(session: Session, name: str, exclude_id=None):
    q = select(Campaign.id).where(func.lower(Campaign.name) == name.lower())
    if exclude_id:
        q = q.where(Campaign.id != exclude_id)
    if session.scalar(q):
        raise Conflict("A campaign with this name already exists.")


def create(session: Session, data: dict) -> Campaign:
    name = get_str(data, "name", required=True, max_len=120)
    _unique(session, name)
    c = Campaign(name=name, description=get_str(data, "description", max_len=2000) or None,
                 status=get_choice(data, "status", CAMPAIGN_STATUSES, default="active"),
                 target_industries=_str_list(data, "target_industries"), target_locations=_str_list(data, "target_locations"))
    session.add(c)
    session.flush()
    return c


def update(session: Session, c: Campaign, data: dict) -> Campaign:
    if "name" in data:
        name = get_str(data, "name", required=True, max_len=120)
        _unique(session, name, c.id)
        c.name = name
    if "description" in data:
        c.description = get_str(data, "description", max_len=2000) or None
    if "status" in data:
        c.status = get_choice(data, "status", CAMPAIGN_STATUSES, required=True)
    if "target_industries" in data:
        c.target_industries = _str_list(data, "target_industries")
    if "target_locations" in data:
        c.target_locations = _str_list(data, "target_locations")
    return c


# ------------------------------------------------------------------ membership
def add_leads(session: Session, cid: int, lead_ids: list) -> int:
    c = get(session, cid)
    existing = set(session.scalars(select(CampaignMember.lead_id).where(CampaignMember.campaign_id == cid)))
    n = 0
    for lead in session.scalars(select(Lead).where(Lead.id.in_(lead_ids))):
        if lead.id not in existing:
            session.add(CampaignMember(campaign=c, lead=lead))
            session.add(Activity(lead_id=lead.id, type="system", campaign_id=cid, body=f"Added to campaign '{c.name}'."))
            n += 1
    session.flush()
    return n


def remove_leads(session: Session, cid: int, lead_ids: list) -> int:
    c = get(session, cid)
    n = 0
    for m in session.scalars(select(CampaignMember).where(CampaignMember.campaign_id == cid, CampaignMember.lead_id.in_(lead_ids))):
        session.add(Activity(lead_id=m.lead_id, type="system", campaign_id=None, body=f"Removed from campaign '{c.name}'."))
        session.delete(m)
        n += 1
    return n


def members(session: Session, cid: int, state: str | None = None) -> list:
    from .leads import serialize_lead, stage_map
    get(session, cid)
    q = select(CampaignMember).where(CampaignMember.campaign_id == cid).order_by(CampaignMember.added_at)
    if state:
        q = q.where(CampaignMember.state == get_choice({"s": state}, "s", MEMBER_STATES, required=True))
    stages = stage_map(session)
    out = []
    for m in session.scalars(q):
        d = serialize_lead(m.lead, stages=stages)
        d["member"] = {"state": m.state, "attempts": m.attempts, "last_attempt_at": iso(m.last_attempt_at),
                       "responded_at": iso(m.responded_at), "converted_at": iso(m.converted_at)}
        out.append(d)
    return out


# ------------------------------------------------------------------ outreach tracking
def _member(session: Session, lead: Lead, cid: int) -> CampaignMember:
    m = session.scalar(select(CampaignMember).where(CampaignMember.campaign_id == cid, CampaignMember.lead_id == lead.id))
    if not m:
        raise ValidationError("This lead is not in that campaign. Add it to the campaign first.", details={"campaign_id": "not a member"})
    return m


def record_outreach(session: Session, lead: Lead, cid: int, type_: str, outcome: str | None) -> CampaignMember:
    """Called when an interaction is logged against a campaign. Never sends anything."""
    get(session, cid)
    m = _member(session, lead, cid)
    now = utcnow()
    if type_ in OUTREACH_TYPES:
        if lead.do_not_contact and type_ in ("call", "email", "whatsapp", "sms"):
            raise ValidationError("This lead is marked do-not-contact. Remove the flag before recording outreach.")
        m.attempts += 1
        m.last_attempt_at = now
        if m.state == "not_contacted":
            m.state = "contacted"
    if outcome in POSITIVE_RESPONSE_OUTCOMES and m.state in ("not_contacted", "contacted"):
        m.state = "declined" if outcome == "negative" else "responded"
        m.responded_at = m.responded_at or now
    return m


def mark_converted(session: Session, cid: int, lead: Lead, *, set_won: bool = False) -> CampaignMember:
    """Explicit conversion. Optionally moves the lead to the first 'won' stage (only when the user asks)."""
    c = get(session, cid)
    m = _member(session, lead, cid)
    m.state, m.converted_at = "converted", utcnow()
    m.responded_at = m.responded_at or m.converted_at
    session.add(Activity(lead=lead, type="system", campaign_id=cid, body=f"Conversion recorded for campaign '{c.name}'."))
    if set_won:
        from .leads import update_lead
        won = session.scalar(select(PipelineStage.key).where(PipelineStage.kind == "won").order_by(PipelineStage.position).limit(1))
        if won:
            update_lead(session, lead, {"status": won})
    return m


def set_member_state(session: Session, cid: int, lead: Lead, state: str) -> CampaignMember:
    state = get_choice({"state": state}, "state", MEMBER_STATES, required=True)
    m = _member(session, lead, cid)
    m.state = state
    now = utcnow()
    if state in ("responded", "declined", "converted"):
        m.responded_at = m.responded_at or now
    if state == "converted":
        m.converted_at = m.converted_at or now
    return m
