"""Relational schema.

Business  = a real-world company (deduplicated across searches/providers).
Lead      = our CRM record for a business (status, notes, score, campaign).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (JSON, CheckConstraint, Column, Table, DateTime, Float, ForeignKey, Index, Integer, MetaData,
                        String, Text, UniqueConstraint, Boolean)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .util import utcnow

WEBSITE_STATUSES = ["no_website", "social_only", "has_website"]
# Interaction channels a user can record. "status_change" / "system" are written by the app.
CHANNELS = ["call", "email", "whatsapp", "sms", "meeting", "visit", "social", "other"]
ACTIVITY_TYPES = ["note"] + CHANNELS + ["status_change", "system"]
OUTCOMES = ["no_answer", "no_reply", "spoke", "replied", "positive", "negative", "meeting_booked", "wrong_contact"]
POSITIVE_RESPONSE_OUTCOMES = {"spoke", "replied", "positive", "meeting_booked", "negative"}  # any real response
CAMPAIGN_STATUSES = ["active", "paused", "archived"]
MEMBER_STATES = ["not_contacted", "contacted", "responded", "converted", "declined"]
PRIORITIES = ["low", "normal", "high", "urgent"]
CONTACT_KINDS = ["phone", "intl_phone", "email", "whatsapp", "facebook", "instagram", "linkedin", "twitter",
                 "youtube", "tiktok"]
SOCIAL_KINDS = ["facebook", "instagram", "linkedin", "twitter", "youtube", "tiktok"]
# verified: found in a public source we can cite; inferred: derived, never used for click-to-contact;
# user_provided: typed in by the user.
DATA_STATES = ["verified", "inferred", "user_provided"]
WEB_PRESENCE = ["no_website", "inaccessible", "needs_improvement", "technical_issues", "strong", "not_audited"]
STAGE_KINDS = ["open", "won", "lost"]
DEFAULT_STAGES = [
    {"key": "new", "name": "New", "color": "slate", "kind": "open"},
    {"key": "qualified", "name": "Qualified", "color": "amber", "kind": "open"},
    {"key": "contacted", "name": "Contacted", "color": "blue", "kind": "open"},
    {"key": "interested", "name": "Interested", "color": "violet", "kind": "open"},
    {"key": "proposal", "name": "Proposal", "color": "violet", "kind": "open"},
    {"key": "won", "name": "Won", "color": "green", "kind": "won"},
    {"key": "lost", "name": "Lost", "color": "gray", "kind": "lost"},
]

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class User(Base, TimestampMixin):
    """Local user accounts. The app currently runs single-user; a default user is created on first run."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[Optional[str]] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="owner", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Business(Base, TimestampMixin):
    __tablename__ = "businesses"
    __table_args__ = (
        UniqueConstraint("provider", "provider_place_id", name="uq_businesses_provider_place"),
        Index("ix_businesses_dedupe_key", "dedupe_key"),
        Index("ix_businesses_website_status", "website_status"),
        Index("ix_businesses_country_city", "country", "city"),
        Index("ix_businesses_web_presence", "web_presence"),
        Index("ix_businesses_first_seen", "first_seen_at"),
        CheckConstraint("review_count >= 0", name="review_count_nonneg"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_place_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    category: Mapped[Optional[str]] = mapped_column(String(120))
    address: Mapped[Optional[str]] = mapped_column(String(500))
    city: Mapped[Optional[str]] = mapped_column(String(120))
    region: Mapped[Optional[str]] = mapped_column(String(120))
    country: Mapped[Optional[str]] = mapped_column(String(120))
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    website: Mapped[Optional[str]] = mapped_column(String(1000))
    website_status: Mapped[str] = mapped_column(String(20), default="no_website", nullable=False)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    review_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    maps_url: Mapped[Optional[str]] = mapped_column(String(1000))
    business_status: Mapped[str] = mapped_column(String(40), default="OPERATIONAL", nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # --- enrichment / provenance
    description: Mapped[Optional[str]] = mapped_column(Text)
    industry: Mapped[Optional[str]] = mapped_column(String(120))
    data_source: Mapped[Optional[str]] = mapped_column(String(120))     # provider that first found it
    enriched_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # {field: {"state": verified|inferred|unavailable|user_provided, "source": str, "url": str, "at": iso}}
    field_status: Mapped[Optional[dict]] = mapped_column(JSON)
    web_presence: Mapped[str] = mapped_column(String(24), default="not_audited", nullable=False)

    lead: Mapped[Optional["Lead"]] = relationship(back_populates="business", uselist=False,
                                                  cascade="all, delete-orphan")
    contacts: Mapped[list["ContactDetail"]] = relationship(back_populates="business",
                                                           cascade="all, delete-orphan",
                                                           order_by="ContactDetail.id")
    audits: Mapped[list["WebsiteAudit"]] = relationship(back_populates="business",
                                                        cascade="all, delete-orphan",
                                                        order_by="WebsiteAudit.created_at.desc(), WebsiteAudit.id.desc()")
    enrichment_runs: Mapped[list["EnrichmentRun"]] = relationship(back_populates="business", cascade="all, delete-orphan",
                                                                  order_by="EnrichmentRun.id.desc()")


class ContactDetail(Base, TimestampMixin):
    __tablename__ = "contact_details"
    __table_args__ = (UniqueConstraint("business_id", "kind", "value", name="uq_contact_details_unique"),
                      Index("ix_contact_details_business_id", "business_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # phone | intl_phone | email | whatsapp
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[Optional[str]] = mapped_column(String(80))
    source: Mapped[str] = mapped_column(String(80), default="provider", nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="verified", nullable=False)
    source_url: Mapped[Optional[str]] = mapped_column(String(1000))
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    business: Mapped[Business] = relationship(back_populates="contacts")


class Campaign(Base, TimestampMixin):
    __tablename__ = "campaigns"
    __table_args__ = (UniqueConstraint("name", name="uq_campaigns_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    target_industries: Mapped[Optional[list]] = mapped_column(JSON)
    target_locations: Mapped[Optional[list]] = mapped_column(JSON)
    members: Mapped[list["CampaignMember"]] = relationship(back_populates="campaign", cascade="all, delete-orphan")


class CampaignMember(Base):
    """A lead's participation in a campaign, with manual-outreach tracking."""
    __tablename__ = "campaign_members"
    __table_args__ = (UniqueConstraint("campaign_id", "lead_id", name="uq_campaign_members_pair"),
                      Index("ix_campaign_members_lead_id", "lead_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="not_contacted", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    converted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    campaign: Mapped[Campaign] = relationship(back_populates="members")
    lead: Mapped["Lead"] = relationship(back_populates="memberships")


class PipelineStage(Base):
    """Customisable pipeline. Lead.status stores PipelineStage.key."""
    __tablename__ = "pipeline_stages"
    __table_args__ = (UniqueConstraint("key", name="uq_pipeline_stages_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    color: Mapped[str] = mapped_column(String(20), default="slate", nullable=False)
    kind: Mapped[str] = mapped_column(String(10), default="open", nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


lead_tags = Table(
    "lead_tags", Base.metadata,
    Column("lead_id", ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("name", name="uq_tags_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    leads: Mapped[list["Lead"]] = relationship(secondary=lead_tags, back_populates="tags")


class Lead(Base, TimestampMixin):
    __tablename__ = "leads"
    __table_args__ = (
        UniqueConstraint("business_id", name="uq_leads_business_id"),
        Index("ix_leads_status", "status"),
        Index("ix_leads_priority", "priority"),
        Index("ix_leads_score", "score"),
        Index("ix_leads_created", "created_at"),
        Index("ix_leads_last_contacted", "last_contacted_at"),
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="score_range"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    assigned_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(40), default="new", nullable=False)
    niche: Mapped[Optional[str]] = mapped_column(String(120))
    area: Mapped[Optional[str]] = mapped_column(String(255))
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    priority: Mapped[str] = mapped_column(String(10), default="normal", nullable=False)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    score: Mapped[Optional[int]] = mapped_column(Integer)
    score_breakdown: Mapped[Optional[dict]] = mapped_column(JSON)   # full explanation, see services/scoring.py
    last_contacted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    business: Mapped[Business] = relationship(back_populates="lead")
    tags: Mapped[list[Tag]] = relationship(secondary=lead_tags, back_populates="leads", order_by="Tag.name")
    memberships: Mapped[list[CampaignMember]] = relationship(back_populates="lead", cascade="all, delete-orphan")
    activities: Mapped[list["Activity"]] = relationship(back_populates="lead", cascade="all, delete-orphan",
                                                        order_by="Activity.created_at.desc(), Activity.id.desc()")
    tasks: Mapped[list["FollowUpTask"]] = relationship(back_populates="lead", cascade="all, delete-orphan",
                                                       order_by="FollowUpTask.due_at")
    scores: Mapped[list["LeadScore"]] = relationship(back_populates="lead", cascade="all, delete-orphan",
                                                     order_by="LeadScore.created_at.desc()")


class LeadScore(Base):
    """History of computed scores (a row is added only when the score changes)."""
    __tablename__ = "lead_scores"
    __table_args__ = (Index("ix_lead_scores_lead_id", "lead_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    breakdown: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    lead: Mapped[Lead] = relationship(back_populates="scores")


class Activity(Base):
    __tablename__ = "activities"
    __table_args__ = (Index("ix_activities_lead_id_created", "lead_id", "created_at"),
                      Index("ix_activities_created", "created_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    type: Mapped[str] = mapped_column(String(20), default="note", nullable=False)
    outcome: Mapped[Optional[str]] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    lead: Mapped[Lead] = relationship(back_populates="activities")
    campaign: Mapped[Optional[Campaign]] = relationship()


class FollowUpTask(Base, TimestampMixin):
    __tablename__ = "follow_up_tasks"
    __table_args__ = (Index("ix_follow_up_tasks_due", "completed_at", "due_at"),
                      Index("ix_follow_up_tasks_lead_id", "lead_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    assigned_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), default="normal", nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    remind_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    reminder_dismissed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completion_note: Mapped[Optional[str]] = mapped_column(Text)
    lead: Mapped[Lead] = relationship(back_populates="tasks")
    campaign: Mapped[Optional[Campaign]] = relationship()


class WebsiteAudit(Base):
    __tablename__ = "website_audits"
    __table_args__ = (Index("ix_website_audits_business_id", "business_id", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    final_url: Mapped[Optional[str]] = mapped_column(String(1000))
    status_code: Mapped[Optional[int]] = mapped_column(Integer)
    response_ms: Mapped[Optional[int]] = mapped_column(Integer)
    is_https: Mapped[Optional[bool]] = mapped_column(Boolean)
    title: Mapped[Optional[str]] = mapped_column(String(500))
    meta_description: Mapped[Optional[str]] = mapped_column(String(1000))
    checks: Mapped[Optional[dict]] = mapped_column(JSON)
    issues: Mapped[Optional[list]] = mapped_column(JSON)
    quality_score: Mapped[Optional[int]] = mapped_column(Integer)  # 0-100, higher = better; None if nothing measured
    category_scores: Mapped[Optional[dict]] = mapped_column(JSON)  # technical/seo/accessibility/mobile/performance
    classification: Mapped[Optional[str]] = mapped_column(String(24))
    ssl: Mapped[Optional[dict]] = mapped_column(JSON)
    link_check: Mapped[Optional[dict]] = mapped_column(JSON)
    psi: Mapped[Optional[dict]] = mapped_column(JSON)               # PageSpeed Insights / Lighthouse result, if run
    engine_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    business: Mapped[Business] = relationship(back_populates="audits")


class Job(Base):
    """Persisted background job (search or audit batch)."""
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    message: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    payload: Mapped[Optional[dict]] = mapped_column(JSON)
    result: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class SearchHistory(Base):
    __tablename__ = "search_history"
    __table_args__ = (Index("ix_search_history_signature", "signature"),
                      Index("ix_search_history_created", "created_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    signature: Mapped[str] = mapped_column(String(600), nullable=False)
    query_text: Mapped[str] = mapped_column(String(500), nullable=False)
    category: Mapped[Optional[str]] = mapped_column(String(120))
    industry: Mapped[Optional[str]] = mapped_column(String(120))
    country: Mapped[Optional[str]] = mapped_column(String(120))
    region: Mapped[Optional[str]] = mapped_column(String(120))
    city: Mapped[Optional[str]] = mapped_column(String(120))
    custom_location: Mapped[Optional[str]] = mapped_column(String(255))
    radius_m: Mapped[Optional[int]] = mapped_column(Integer)
    keywords: Mapped[Optional[str]] = mapped_column(String(255))
    website_filter: Mapped[str] = mapped_column(String(20), default="any", nullable=False)
    business_status_filter: Mapped[str] = mapped_column(String(30), default="OPERATIONAL", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="completed", nullable=False)
    pages: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    requests_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    results_found: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_businesses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_businesses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class EnrichmentRun(Base):
    """One enrichment attempt: what was checked, what was found, what was unavailable."""
    __tablename__ = "enrichment_runs"
    __table_args__ = (Index("ix_enrichment_runs_business_id", "business_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="completed", nullable=False)
    sources: Mapped[Optional[list]] = mapped_column(JSON)       # [{"source": ..., "url": ..., "result": ...}]
    found: Mapped[Optional[dict]] = mapped_column(JSON)         # {"emails": 1, "social": 2, ...}
    notes: Mapped[Optional[list]] = mapped_column(JSON)         # human-readable messages (e.g. robots.txt blocked)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    business: Mapped[Business] = relationship(back_populates="enrichment_runs")


class SearchResult(Base):
    """Persistent record of which businesses each search returned (for reviewing a run later)."""
    __tablename__ = "search_results"
    __table_args__ = (UniqueConstraint("search_id", "business_id", name="uq_search_results_pair"),
                      Index("ix_search_results_business_id", "business_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int] = mapped_column(ForeignKey("search_history.id", ondelete="CASCADE"), nullable=False)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False)
    is_new: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    business: Mapped[Business] = relationship()


class ApiUsage(Base):
    """Ledger of external API requests, used for quota management."""
    __tablename__ = "api_usage"
    __table_args__ = (Index("ix_api_usage_provider_created", "provider", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    requests: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LoginAttempt(Base):
    """Failed sign-ins, kept in the database so throttling holds across worker processes."""
    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class SavedFilter(Base, TimestampMixin):
    """A named set of lead-list filters."""
    __tablename__ = "saved_filters"
    __table_args__ = (UniqueConstraint("name", name="uq_saved_filters_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    query: Mapped[dict] = mapped_column(JSON, default=dict)
