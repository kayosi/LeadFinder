"""advanced lead intelligence

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24 09:56:38.955610
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


from datetime import datetime, timezone

STAGES = [("new", "New", "slate", "open"), ("qualified", "Qualified", "amber", "open"),
          ("contacted", "Contacted", "blue", "open"), ("interested", "Interested", "violet", "open"),
          ("proposal", "Proposal", "violet", "open"), ("won", "Won", "green", "won"), ("lost", "Lost", "gray", "lost")]
# Prompt-1 statuses -> new pipeline stage keys. Anything unknown becomes "new".
STATUS_MAP = {"new": "new", "called - no answer": "contacted", "called - not interested": "lost",
              "interested": "interested", "meeting booked": "interested", "won": "won", "lost": "lost"}


def _migrate_data(bind) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    meta = sa.MetaData()
    stages = sa.Table("pipeline_stages", meta, autoload_with=bind)
    leads = sa.Table("leads", meta, autoload_with=bind)
    acts = sa.Table("activities", meta, autoload_with=bind)
    members = sa.Table("campaign_members", meta, autoload_with=bind)
    usage = sa.Table("api_usage", meta, autoload_with=bind)
    hist = sa.Table("search_history", meta, autoload_with=bind)

    bind.execute(sa.insert(stages), [dict(key=k, name=n, color=c, kind=kd, position=i)
                                     for i, (k, n, c, kd) in enumerate(STAGES)])
    names = {k: n for k, n, _, _ in STAGES}
    for row in bind.execute(sa.select(leads.c.id, leads.c.status, leads.c.campaign_id, leads.c.created_at)).all():
        new = STATUS_MAP.get(row.status, "new")
        if new != row.status:
            bind.execute(sa.update(leads).where(leads.c.id == row.id).values(status=new))
            if row.status != "new":
                bind.execute(sa.insert(acts).values(
                    lead_id=row.id, type="system", created_at=now,
                    body=f"Status migrated from '{row.status}' to '{names[new]}' (pipeline update)."))
        if row.campaign_id:
            bind.execute(sa.insert(members).values(campaign_id=row.campaign_id, lead_id=row.id, state="not_contacted",
                                                   attempts=0, added_at=row.created_at or now))
    for r in bind.execute(sa.select(hist.c.provider, hist.c.requests_used, hist.c.created_at)
                          .where(hist.c.requests_used > 0)).all():
        bind.execute(sa.insert(usage).values(provider=r.provider, requests=r.requests_used, created_at=r.created_at))


def upgrade() -> None:
    op.create_table('api_usage',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('requests', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_api_usage'))
    )
    with op.batch_alter_table('api_usage', schema=None) as batch_op:
        batch_op.create_index('ix_api_usage_provider_created', ['provider', 'created_at'], unique=False)

    op.create_table('pipeline_stages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=40), nullable=False),
    sa.Column('name', sa.String(length=60), nullable=False),
    sa.Column('color', sa.String(length=20), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_pipeline_stages')),
    sa.UniqueConstraint('key', name='uq_pipeline_stages_key')
    )
    op.create_table('tags',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=40), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tags')),
    sa.UniqueConstraint('name', name='uq_tags_name')
    )
    op.create_table('enrichment_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('business_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('sources', sa.JSON(), nullable=True),
    sa.Column('found', sa.JSON(), nullable=True),
    sa.Column('notes', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], name=op.f('fk_enrichment_runs_business_id_businesses'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_enrichment_runs'))
    )
    with op.batch_alter_table('enrichment_runs', schema=None) as batch_op:
        batch_op.create_index('ix_enrichment_runs_business_id', ['business_id'], unique=False)

    op.create_table('campaign_members',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('campaign_id', sa.Integer(), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=False),
    sa.Column('state', sa.String(length=20), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('added_at', sa.DateTime(), nullable=False),
    sa.Column('last_attempt_at', sa.DateTime(), nullable=True),
    sa.Column('responded_at', sa.DateTime(), nullable=True),
    sa.Column('converted_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], name=op.f('fk_campaign_members_campaign_id_campaigns'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_campaign_members_lead_id_leads'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_campaign_members')),
    sa.UniqueConstraint('campaign_id', 'lead_id', name='uq_campaign_members_pair')
    )
    with op.batch_alter_table('campaign_members', schema=None) as batch_op:
        batch_op.create_index('ix_campaign_members_lead_id', ['lead_id'], unique=False)

    op.create_table('lead_tags',
    sa.Column('lead_id', sa.Integer(), nullable=False),
    sa.Column('tag_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name=op.f('fk_lead_tags_lead_id_leads'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tag_id'], ['tags.id'], name=op.f('fk_lead_tags_tag_id_tags'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('lead_id', 'tag_id', name=op.f('pk_lead_tags'))
    )
    op.create_table('search_results',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('search_id', sa.Integer(), nullable=False),
    sa.Column('business_id', sa.Integer(), nullable=False),
    sa.Column('is_new', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], name=op.f('fk_search_results_business_id_businesses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['search_id'], ['search_history.id'], name=op.f('fk_search_results_search_id_search_history'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_search_results')),
    sa.UniqueConstraint('search_id', 'business_id', name='uq_search_results_pair')
    )
    with op.batch_alter_table('search_results', schema=None) as batch_op:
        batch_op.create_index('ix_search_results_business_id', ['business_id'], unique=False)

    with op.batch_alter_table('activities', schema=None) as batch_op:
        batch_op.add_column(sa.Column('campaign_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('outcome', sa.String(length=20), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_activities_campaign_id_campaigns'), 'campaigns', ['campaign_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('businesses', schema=None) as batch_op:
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('industry', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('data_source', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('enriched_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('last_verified_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('field_status', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('web_presence', sa.String(length=24), nullable=False, server_default='not_audited'))

    with op.batch_alter_table('campaigns', schema=None) as batch_op:
        batch_op.add_column(sa.Column('target_industries', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('target_locations', sa.JSON(), nullable=True))

    with op.batch_alter_table('contact_details', schema=None) as batch_op:
        batch_op.add_column(sa.Column('state', sa.String(length=20), nullable=False, server_default='verified'))
        batch_op.add_column(sa.Column('source_url', sa.String(length=1000), nullable=True))
        batch_op.add_column(sa.Column('verified_at', sa.DateTime(), nullable=True))
        batch_op.alter_column('source',
               existing_type=sa.VARCHAR(length=40),
               type_=sa.String(length=80),
               existing_nullable=False)

    with op.batch_alter_table('follow_up_tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('campaign_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('priority', sa.String(length=10), nullable=False, server_default='normal'))
        batch_op.add_column(sa.Column('remind_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('reminder_dismissed_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('completion_note', sa.Text(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_follow_up_tasks_campaign_id_campaigns'), 'campaigns', ['campaign_id'], ['id'], ondelete='SET NULL')

    _migrate_data(op.get_bind())

    with op.batch_alter_table('leads', schema=None) as batch_op:
        batch_op.add_column(sa.Column('priority', sa.String(length=10), nullable=False, server_default='normal'))
        batch_op.add_column(sa.Column('do_not_contact', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.drop_index(batch_op.f('ix_leads_campaign_id'))
        batch_op.create_index('ix_leads_priority', ['priority'], unique=False)
        batch_op.drop_constraint(batch_op.f('fk_leads_campaign_id_campaigns'), type_='foreignkey')
        batch_op.drop_column('campaign_id')

    with op.batch_alter_table('website_audits', schema=None) as batch_op:
        batch_op.add_column(sa.Column('category_scores', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('classification', sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column('ssl', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('link_check', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('psi', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('engine_version', sa.Integer(), nullable=False, server_default='1'))



def downgrade() -> None:
    # Data note: downgrading restores the schema but not the old status vocabulary / campaign links.
    with op.batch_alter_table('website_audits', schema=None) as batch_op:
        batch_op.drop_column('engine_version')
        batch_op.drop_column('psi')
        batch_op.drop_column('link_check')
        batch_op.drop_column('ssl')
        batch_op.drop_column('classification')
        batch_op.drop_column('category_scores')

    with op.batch_alter_table('leads', schema=None) as batch_op:
        batch_op.add_column(sa.Column('campaign_id', sa.INTEGER(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_leads_campaign_id_campaigns'), 'campaigns', ['campaign_id'], ['id'], ondelete='SET NULL')
        batch_op.drop_index('ix_leads_priority')
        batch_op.create_index(batch_op.f('ix_leads_campaign_id'), ['campaign_id'], unique=False)
        batch_op.drop_column('do_not_contact')
        batch_op.drop_column('priority')

    with op.batch_alter_table('follow_up_tasks', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_follow_up_tasks_campaign_id_campaigns'), type_='foreignkey')
        batch_op.drop_column('completion_note')
        batch_op.drop_column('reminder_dismissed_at')
        batch_op.drop_column('remind_at')
        batch_op.drop_column('priority')
        batch_op.drop_column('notes')
        batch_op.drop_column('campaign_id')

    with op.batch_alter_table('contact_details', schema=None) as batch_op:
        batch_op.alter_column('source',
               existing_type=sa.String(length=80),
               type_=sa.VARCHAR(length=40),
               existing_nullable=False)
        batch_op.drop_column('verified_at')
        batch_op.drop_column('source_url')
        batch_op.drop_column('state')

    with op.batch_alter_table('campaigns', schema=None) as batch_op:
        batch_op.drop_column('target_locations')
        batch_op.drop_column('target_industries')

    with op.batch_alter_table('businesses', schema=None) as batch_op:
        batch_op.drop_column('web_presence')
        batch_op.drop_column('field_status')
        batch_op.drop_column('last_verified_at')
        batch_op.drop_column('enriched_at')
        batch_op.drop_column('data_source')
        batch_op.drop_column('industry')
        batch_op.drop_column('description')

    with op.batch_alter_table('activities', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_activities_campaign_id_campaigns'), type_='foreignkey')
        batch_op.drop_column('outcome')
        batch_op.drop_column('campaign_id')

    with op.batch_alter_table('search_results', schema=None) as batch_op:
        batch_op.drop_index('ix_search_results_business_id')

    op.drop_table('search_results')
    op.drop_table('lead_tags')
    with op.batch_alter_table('campaign_members', schema=None) as batch_op:
        batch_op.drop_index('ix_campaign_members_lead_id')

    op.drop_table('campaign_members')
    with op.batch_alter_table('enrichment_runs', schema=None) as batch_op:
        batch_op.drop_index('ix_enrichment_runs_business_id')

    op.drop_table('enrichment_runs')
    op.drop_table('tags')
    op.drop_table('pipeline_stages')
    with op.batch_alter_table('api_usage', schema=None) as batch_op:
        batch_op.drop_index('ix_api_usage_provider_created')

    op.drop_table('api_usage')
    # ### end Alembic commands ###
