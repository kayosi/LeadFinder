"""initial schema

Revision ID: 0001
Revises: 
Create Date: 2026-12-21 20:19:37.241213
"""
from alembic import op
import sqlalchemy as sa
import re
from datetime import datetime, timezone

LEGACY_STATUSES = {"new", "called - no answer", "called - not interested", "interested",
                   "meeting booked", "won", "lost"}


def _legacy_present(bind) -> bool:
    insp = sa.inspect(bind)
    if "leads" not in insp.get_table_names():
        return False
    return "place_id" in {c["name"] for c in insp.get_columns("leads")}


def _norm(text: str) -> str:
    text = re.sub(r"['\u2019`]", "", (text or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def _split_area(area: str):
    """'Houston, TX' -> (city, region, country). Only US state codes are inferred as US."""
    parts = [p.strip() for p in (area or "").split(",") if p.strip()]
    city = parts[0] if parts else None
    region = parts[1] if len(parts) > 1 else None
    country = "US" if region and re.fullmatch(r"[A-Z]{2}", region) else None
    return city, region, country


def _copy_legacy_data(bind) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    meta = sa.MetaData()
    legacy = sa.Table("legacy_leads", meta, autoload_with=bind)
    businesses = sa.Table("businesses", meta, autoload_with=bind)
    leads = sa.Table("leads", meta, autoload_with=bind)
    contacts = sa.Table("contact_details", meta, autoload_with=bind)
    biz_rows, lead_rows, contact_rows = [], [], []
    seen = set()
    for i, r in enumerate(bind.execute(sa.select(legacy)).mappings(), start=1):
        pid = r["place_id"]
        if not pid or pid in seen:
            continue
        seen.add(pid)
        city, region, country = _split_area(r["area"])
        phone = r["phone"] or ""
        ws = r["website_status"] if r["website_status"] in ("no_website", "social_only", "has_website") else (
            "has_website" if r["website"] else "no_website")
        biz_rows.append(dict(
            id=i, provider="google_places", provider_place_id=pid, name=r["name"] or "(unnamed)",
            dedupe_key=_norm(r["name"]) + "|" + (_digits(phone) or _norm(r["address"])),
            category=r["niche"], address=r["address"], city=city, region=region, country=country,
            website=r["website"] or None, website_status=ws, rating=r["rating"],
            review_count=max(int(r["review_count"] or 0), 0), maps_url=r["maps_link"],
            business_status="OPERATIONAL", first_seen_at=now, last_seen_at=now,
            created_at=now, updated_at=now))
        status = r["status"] if r["status"] in LEGACY_STATUSES else "new"
        lead_rows.append(dict(id=i, business_id=i, status=status, niche=r["niche"], area=r["area"],
                              notes=r["notes"] or "", created_at=now, updated_at=now))
        for kind, val in (("phone", r["phone"]), ("intl_phone", r["intl_phone"])):
            if val:
                contact_rows.append(dict(business_id=i, kind=kind, value=val, source="legacy",
                                         created_at=now, updated_at=now))
    for table, rows in ((businesses, biz_rows), (leads, lead_rows), (contacts, contact_rows)):
        for k in range(0, len(rows), 500):
            bind.execute(sa.insert(table), rows[k:k + 500])

    if "legacy_searched" in sa.inspect(bind).get_table_names():
        hist = sa.Table("search_history", meta, autoload_with=bind)
        old = sa.Table("legacy_searched", meta, autoload_with=bind)
        rows = []
        for r in bind.execute(sa.select(old)).mappings():
            q = (r["query"] or "").strip()
            if q:
                rows.append(dict(provider="google_places", signature="google_places|" + q.lower() + "|r0|any",
                                 query_text=q, website_filter="any", business_status_filter="OPERATIONAL",
                                 status="completed", pages=0, requests_used=0, results_found=0,
                                 new_businesses=0, updated_businesses=0, created_at=now, finished_at=now))
        if rows:
            bind.execute(sa.insert(hist), rows)



revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    legacy = _legacy_present(bind)
    if legacy:
        # Pre-refactor databases already have a table called "leads" with a different shape.
        # Keep the old data untouched as legacy_* backup tables, then copy it into the new schema.
        op.rename_table("leads", "legacy_leads")
        if "searched" in sa.inspect(bind).get_table_names():
            op.rename_table("searched", "legacy_searched")

    op.create_table('app_settings',
    sa.Column('key', sa.String(length=80), nullable=False),
    sa.Column('value', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('key', name=op.f('pk_app_settings'))
    )
    op.create_table('businesses',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('provider_place_id', sa.String(length=255), nullable=False),
    sa.Column('name', sa.String(length=300), nullable=False),
    sa.Column('dedupe_key', sa.String(length=400), nullable=False),
    sa.Column('category', sa.String(length=120), nullable=True),
    sa.Column('address', sa.String(length=500), nullable=True),
    sa.Column('city', sa.String(length=120), nullable=True),
    sa.Column('region', sa.String(length=120), nullable=True),
    sa.Column('country', sa.String(length=120), nullable=True),
    sa.Column('latitude', sa.Float(), nullable=True),
    sa.Column('longitude', sa.Float(), nullable=True),
    sa.Column('website', sa.String(length=1000), nullable=True),
    sa.Column('website_status', sa.String(length=20), nullable=False),
    sa.Column('rating', sa.Float(), nullable=True),
    sa.Column('review_count', sa.Integer(), nullable=False),
    sa.Column('maps_url', sa.String(length=1000), nullable=True),
    sa.Column('business_status', sa.String(length=40), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('review_count >= 0', name=op.f('ck_businesses_review_count_nonneg')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_businesses')),
    sa.UniqueConstraint('provider', 'provider_place_id', name='uq_businesses_provider_place')
    )
    with op.batch_alter_table('businesses', schema=None) as batch_op:
        batch_op.create_index('ix_businesses_country_city', ['country', 'city'], unique=False)
        batch_op.create_index('ix_businesses_dedupe_key', ['dedupe_key'], unique=False)
        batch_op.create_index('ix_businesses_website_status', ['website_status'], unique=False)

    op.create_table('campaigns',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_campaigns')),
    sa.UniqueConstraint('name', name='uq_campaigns_name')
    )
    op.create_table('jobs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=30), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.Column('done', sa.Integer(), nullable=False),
    sa.Column('message', sa.String(length=500), nullable=False),
    sa.Column('cancel_requested', sa.Boolean(), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=True),
    sa.Column('result', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('started_at', sa.DateTime(), nullable=True),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_jobs'))
    )
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.create_index('ix_jobs_status', ['status'], unique=False)

    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=True),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email'))
    )
    op.create_table('contact_details',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('business_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('value', sa.String(length=255), nullable=False),
    sa.Column('label', sa.String(length=80), nullable=True),
    sa.Column('source', sa.String(length=40), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], name=op.f('fk_contact_details_business_id_businesses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_contact_details')),
    sa.UniqueConstraint('business_id', 'kind', 'value', name='uq_contact_details_unique')
    )
    with op.batch_alter_table('contact_details', schema=None) as batch_op:
        batch_op.create_index('ix_contact_details_business_id', ['business_id'], unique=False)

    op.create_table('leads',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('business_id', sa.Integer(), nullable=False),
    sa.Column('campaign_id', sa.Integer(), nullable=True),
    sa.Column('assigned_user_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=40), nullable=False),
    sa.Column('niche', sa.String(length=120), nullable=True),
    sa.Column('area', sa.String(length=255), nullable=True),
    sa.Column('notes', sa.Text(), nullable=False),
    sa.Column('score', sa.Integer(), nullable=True),
    sa.Column('score_breakdown', sa.JSON(), nullable=True),
    sa.Column('last_contacted_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('score IS NULL OR (score >= 0 AND score <= 100)', name=op.f('ck_leads_score_range')),
    sa.ForeignKeyConstraint(['assigned_user_id'], ['users.id'], name=op.f('fk_leads_assigned_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], name=op.f('fk_leads_business_id_businesses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], name=op.f('fk_leads_campaign_id_campaigns'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_leads')),
    sa.UniqueConstraint('business_id', name='uq_leads_business_id')
    )
    with op.batch_alter_table('leads', schema=None) as batch_op:
        batch_op.create_index('ix_leads_campaign_id', ['campaign_id'], unique=False)
        batch_op.create_index('ix_leads_score', ['score'], unique=False)
        batch_op.create_index('ix_leads_status', ['status'], unique=False)

    op.create_table('search_history',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('job_id', sa.Integer(), nullable=True),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('signature', sa.String(length=600), nullable=False),
    sa.Column('query_text', sa.String(length=500), nullable=False),
    sa.Column('category', sa.String(length=120), nullable=True),
    sa.Column('industry', sa.String(length=120), nullable=True),
    sa.Column('country', sa.String(length=120), nullable=True),
    sa.Column('region', sa.String(length=120), nullable=True),
    sa.Column('city', sa.String(length=120), nullable=True),
    sa.Column('custom_location', sa.String(length=255), nullable=True),
    sa.Column('radius_m', sa.Integer(), nullable=True),
    sa.Column('keywords', sa.String(length=255), nullable=True),
    sa.Column('website_filter', sa.String(length=20), nullable=False),
    sa.Column('business_status_filter', sa.String(length=30), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('pages', sa.Integer(), nullable=False),
    sa.Column('requests_used', sa.Integer(), nullable=False),
    sa.Column('results_found', sa.Integer(), nullable=False),
    sa.Column('new_businesses', sa.Integer(), nullable=False),
    sa.Column('updated_businesses', sa.Integer(), nullable=False),
    sa.Column('error', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name=op.f('fk_search_history_job_id_jobs'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_search_history'))
    )
    with op.batch_alter_table('search_history', schema=None) as batch_op:
        batch_op.create_index('ix_search_history_created', ['created_at'], unique=False)
        batch_op.create_index('ix_search_history_signature', ['signature'], unique=False)

    op.create_table('website_audits',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('business_id', sa.Integer(), nullable=False),
    sa.Column('url', sa.String(length=1000), nullable=False),
    sa.Column('final_url', sa.String(length=1000), nullable=True),
    sa.Column('status_code', sa.Integer(), nullable=True),
    sa.Column('response_ms', sa.Integer(), nullable=True),
    sa.Column('is_https', sa.Boolean(), nullable=True),
    sa.Column('title', sa.String(length=500), nullable=True),
    sa.Column('meta_description', sa.String(length=1000), nullable=True),
    sa.Column('checks', sa.JSON(), nullable=True),
    sa.Column('issues', sa.JSON(), nullable=True),
    sa.Column('quality_score', sa.Integer(), nullable=True),
    sa.Column('error', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], name=op.f('fk_website_audits_business_id_businesses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_website_audits'))
    )
    with op.batch_alter_table('website_audits', schema=None) as batch_op:
        batch_op.create_index('ix_website_audits_business_id', ['business_id'], unique=False)

    op.create_table('activities',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('type', sa.String(length=20), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_activities_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_activities_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_activities'))
    )
    with op.batch_alter_table('activities', schema=None) as batch_op:
        batch_op.create_index('ix_activities_lead_id_created', ['lead_id', 'created_at'], unique=False)

    op.create_table('follow_up_tasks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=False),
    sa.Column('assigned_user_id', sa.Integer(), nullable=True),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('due_at', sa.DateTime(), nullable=False),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['assigned_user_id'], ['users.id'], name=op.f('fk_follow_up_tasks_assigned_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_follow_up_tasks_lead_id_leads'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_follow_up_tasks'))
    )
    with op.batch_alter_table('follow_up_tasks', schema=None) as batch_op:
        batch_op.create_index('ix_follow_up_tasks_due', ['completed_at', 'due_at'], unique=False)
        batch_op.create_index('ix_follow_up_tasks_lead_id', ['lead_id'], unique=False)

    op.create_table('lead_scores',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=False),
    sa.Column('score', sa.Integer(), nullable=False),
    sa.Column('breakdown', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_lead_scores_lead_id_leads'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_lead_scores'))
    )
    with op.batch_alter_table('lead_scores', schema=None) as batch_op:
        batch_op.create_index('ix_lead_scores_lead_id', ['lead_id'], unique=False)

    if legacy:
        _copy_legacy_data(bind)


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    with op.batch_alter_table('lead_scores', schema=None) as batch_op:
        batch_op.drop_index('ix_lead_scores_lead_id')

    op.drop_table('lead_scores')
    with op.batch_alter_table('follow_up_tasks', schema=None) as batch_op:
        batch_op.drop_index('ix_follow_up_tasks_lead_id')
        batch_op.drop_index('ix_follow_up_tasks_due')

    op.drop_table('follow_up_tasks')
    with op.batch_alter_table('activities', schema=None) as batch_op:
        batch_op.drop_index('ix_activities_lead_id_created')

    op.drop_table('activities')
    with op.batch_alter_table('website_audits', schema=None) as batch_op:
        batch_op.drop_index('ix_website_audits_business_id')

    op.drop_table('website_audits')
    with op.batch_alter_table('search_history', schema=None) as batch_op:
        batch_op.drop_index('ix_search_history_signature')
        batch_op.drop_index('ix_search_history_created')

    op.drop_table('search_history')
    with op.batch_alter_table('leads', schema=None) as batch_op:
        batch_op.drop_index('ix_leads_status')
        batch_op.drop_index('ix_leads_score')
        batch_op.drop_index('ix_leads_campaign_id')

    op.drop_table('leads')
    with op.batch_alter_table('contact_details', schema=None) as batch_op:
        batch_op.drop_index('ix_contact_details_business_id')

    op.drop_table('contact_details')
    op.drop_table('users')
    with op.batch_alter_table('jobs', schema=None) as batch_op:
        batch_op.drop_index('ix_jobs_status')

    op.drop_table('jobs')
    op.drop_table('campaigns')
    with op.batch_alter_table('businesses', schema=None) as batch_op:
        batch_op.drop_index('ix_businesses_website_status')
        batch_op.drop_index('ix_businesses_dedupe_key')
        batch_op.drop_index('ix_businesses_country_city')

    op.drop_table('businesses')
    op.drop_table('app_settings')
    # ### end Alembic commands ###
