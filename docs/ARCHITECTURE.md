# Architecture

```
manage.py / run.py / lead_finder_app.py   entry points
alembic.ini, migrations/                  schema migrations (Alembic)
leadfinder/
  __init__.py        create_app(): config -> migrate -> db -> providers -> jobs -> bootstrap -> web
  config.py          Config dataclass from env / .env (single source of settings)
  logging_config.py  text/JSON logging + secret redaction
  errors.py          AppError hierarchy -> consistent JSON/HTML errors
  validation.py      dependency-free input validators
  db.py              engine, sessionmaker, Database.session() transaction scope
  models.py          SQLAlchemy 2.0 models
  jobs.py            persisted background jobs (thread pool), cancel + progress
  bootstrap.py       default user, interrupted-job recovery, initial scoring
  providers/         discovery provider interface + Google Places + registry
  services/          business logic (no Flask imports)
  web/               Flask blueprints: pages (HTML) and api (JSON), security hooks
  templates/, static/  server-rendered shell + vanilla JS per page
tests/               pytest suite
```

## Layers

1. **web/** parses requests, calls services inside `Database.session()` (one transaction per request: commit on success, rollback on any exception) and serialises results. No business rules live here.
2. **services/** own the rules: ingest/dedup, scoring, discovery loop, audits, CRM mutations, analytics.
3. **providers/** hide external APIs behind `DiscoveryProvider.search_page(params, token) -> ProviderPage`. Services never import `requests` for discovery.
4. **models/db** are the only layer that knows about SQL.

## Data model

- `businesses` - one row per real company. Unique `(provider, provider_place_id)`; indexed `dedupe_key` (normalised name + phone digits, falling back to address) merges the same company arriving under a different place id.
- `leads` - 1:1 with a business (`UNIQUE business_id`): status (a `pipeline_stages.key`), priority, do-not-contact, notes, niche, score, last contact. CRM data is never overwritten by re-discovery.
- `contact_details` - phones, emails, WhatsApp per business, unique `(business, kind, value)`.
- `search_history` - every executed provider search with filters, request/page counts and outcome. `signature` powers "skip already searched".
- `campaigns`, `activities` (timeline), `follow_up_tasks`, `website_audits`, `lead_scores` (score history, appended only on change), `jobs` (persisted progress), `app_settings`, `users`.
- Foreign keys are enforced (`PRAGMA foreign_keys=ON` on SQLite). Deleting a business cascades to its lead, contacts, audits, activities and tasks; deleting a campaign deletes only its `campaign_members` rows. Timestamps are naive UTC.

### Added for lead intelligence (migration 0002)

- `businesses` gained description, industry, data_source, enriched_at, last_verified_at, `field_status` (JSON `{field: {state, source, url, at}}`) and `web_presence`.
- `contact_details` gained `state` (`verified` | `inferred` | `user_provided`), source_url, verified_at. Only verified/user-provided details are contactable.
- `pipeline_stages` (key, name, colour, kind open/won/lost, position); `leads.status` stores the key. `tags` / `lead_tags`.
- `campaign_members` (many-to-many) with outreach state, attempts, response/conversion timestamps. Campaigns have target industries/locations.
- `follow_up_tasks` gained priority, remind_at, reminder dismissal, notes, completion note, campaign link. `activities` gained channel outcome and campaign link.
- `website_audits` gained category scores, classification, SSL, link check, PageSpeed payload and engine version (every audit is kept).
- `enrichment_runs`, `search_results` (persisted per-search results), `api_usage` (quota ledger).

## Intelligence services

- **Providers** (`providers/`): `google_places`, `osm` behind one interface; capability flags (`supports_radius`, `supports_pagination`, `requires_key`) and a `terms_note` are surfaced in the UI.
- **Enrichment** (`services/enrichment.py`): reads the home page and at most one contact page, honours robots.txt, marks `tel:`/`mailto:`/social links *verified*, text-only phones *inferred*, absent fields *unavailable*.
- **Audit engine v2** (`services/audits.py`, `webfetch.py`, `pagespeed.py`): SSRF-guarded fetches, TLS certificate check, sampled broken-link check, markup checks, measured timings, optional Lighthouse. Classification is derived from facts only.
- **Scoring** (`services/scoring.py`): weighted factors; each factor yields a state (measured / reported / unknown / not applicable). Unknown never earns or loses points and only reduces confidence; not-applicable factors leave the maximum. Config lives in `app_settings`.
- **Workflow** (`services/workflow.py`): the background *analyze* job (enrich → audit → rescore) with per-lead failure isolation.
- **Quota** (`services/quota.py`): ledger per provider per month; optional enforcement caps a run mid-search.

## Production hardening (release 3.0, migration 0003)

- **`auth.py`**: users, roles, scrypt hashing, signed cookie sessions, DB-backed login throttling, in-process sliding-window API limiter, central authorization hook, `/login`, `/api/auth/*`, `/api/users`. Auto-disabled on loopback (local-owner mode).
- **`services/analytics.py`**: date-ranged cohort queries over stored rows only (see docstring for each metric's definition; conversion = won ÷ saved leads in range).
- **`services/duplicates.py`**: duplicate signals (phone last-9 digits, email, website domain, normalised name+city), union-find grouping, explicit lossless merge.
- **`services/transfer.py`**: CSV import (parse → validate → plan → commit, per-row savepoints so a bad row never loses others), error report, XLSX export.
- **`web/__init__.py`**: security headers, Origin/CSRF guard, `/healthz`. **`config.py`**: production guard (`production_problems()`).
- **`jobs.py`**: per-job time limit (`JOB_TIMEOUT_MINUTES`) enforced cooperatively; work is committed per item, so a stopped or failed job loses nothing saved.
- Tables added: `login_attempts`, `saved_filters`; composite/extra indexes on leads, businesses, activities, audits.
- `wsgi.py` is the production entry point; `render.yaml`, `requirements-prod.txt`, `requirements.lock` support deployment.

## Migrations

`0001_initial_schema` creates the base schema; if it finds the pre-refactor `leads(place_id, ...)` table it renames it and `searched` to `legacy_leads` / `legacy_searched`, creates the new schema and copies the data across. `0002_advanced_lead_intelligence` adds the tables above and migrates data (status mapping, campaign membership, API-usage back-fill, stage seeding). `0003_production_hardening` adds `login_attempts`, `saved_filters` and performance indexes (no data changes). `tests/test_migration.py` and `tests/test_osm_quota_workflow.py` verifies this and fails if models drift from migrations. Alembic uses batch mode on SQLite.

## Discovery flow

`POST /api/search` -> validate (`parse_search_request`) -> expand category x location into searches -> `JobRunner.submit` -> worker thread runs `run_search_job`: for each search, skip if its signature is already completed, otherwise page through the provider (request cap, cooperative cancel, one DB transaction per page), upsert places, record `search_history`. The browser polls `GET /api/jobs/<id>`. Jobs left running by a crash are marked `interrupted` at start-up.

Google provider: retries timeouts/connection errors/408/429/5xx with exponential back-off, honours `Retry-After`, enforces a minimum interval between calls, never retries 4xx. Radius uses `locationBias.circle` and therefore requires a centre point (lat/lng); country uses `regionCode`.

## Decisions

- **Flask retained**; added SQLAlchemy + Alembic (needed for migrations/PostgreSQL) and python-dotenv. No front-end framework or build step: plain JavaScript keeps `pip install` the only setup.
- **Removed the stdlib shims** (`_local_shims`). They could not support SQLAlchemy/Alembic and doubled the surface to maintain.
- **Single worker process.** Background jobs run in threads of the same process; do not run multiple web workers against one SQLite file.
- **Sessions per operation**, `expire_on_commit=False`, so serialised objects can be used after commit.
- **Optional authentication.** Single local owner by default; sign-in with roles when deployed. Lead assignment (`assigned_user_id`) exists in the schema but is not yet exposed in the UI.
- **In-process jobs and rate limiter** keep deployment simple (no Redis/Celery); the cost is a single-instance constraint, documented in DEPLOYMENT.md.
