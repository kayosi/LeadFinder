# LeadFinder

A local lead-intelligence and light CRM tool. Discover local businesses (Google Places or OpenStreetMap), enrich them with public information, audit their websites with real measurements, get an explainable opportunity score, and work them through a customisable pipeline with campaigns, interaction history and follow-ups, all from a browser dashboard.

Everything runs on your machine. Data lives in a local SQLite file by default and can be moved to PostgreSQL. **LeadFinder never sends messages**: outreach is manual (contact links open your own phone, mail or WhatsApp app, then you record the result).

## The workflow

1. **Find Leads**: search by category and location with provider, radius, keyword, website and business-status filters. Results are saved and reviewable.
2. **Review → Analyze**: select results and *Analyze* (enrich public contacts → audit website → score) in one background job.
3. **Qualify**: move promising leads through your pipeline (New → Qualified → Contacted → Interested → Proposal → Won / Lost, editable in Settings).
4. **Campaigns**: group leads, then contact them manually using *verified* details and log each interaction.
5. **Follow-ups**: dated tasks with priority and in-app reminders; they are only completed when you say so.
6. **Track conversions** per campaign and across the pipeline in Overview and Analytics.

See [`docs/FEATURES.md`](docs/FEATURES.md) for every feature in detail.

## Features at a glance

| Area | What it does |
| --- | --- |
| **Discovery** | Google Places + OpenStreetMap providers; industry, category, country, region, city, custom location, radius, keywords, website and business-status filters; pagination, request estimate, monthly quotas, cancel, history, saved results, duplicate prevention |
| **Enrichment** | Public emails, phones and social profiles from the business's own site; every detail labelled *verified*, *inferred*, *entered by you* or *unavailable*; nothing is invented |
| **Website audits** | HTTP status, HTTPS + certificate validity, mobile viewport, performance timing, title / meta / H1 / canonical / Open Graph, image alt text, form labels, broken-link sampling, optional Lighthouse via PageSpeed Insights; history of every audit |
| **Opportunity score** | 0-100, configurable weights, reasons, factors, suggested services, data-confidence rating; missing data never counts as poor quality; does not predict purchasing |
| **CRM** | Profiles, editing, notes, tags, priority, stages, do-not-contact, interaction log, search / filter / sort, bulk actions, export of selected leads |
| **Campaigns** | Targets, members, attempts / responses / conversions, click-to-contact, explicit conversion tracking |
| **Follow-ups** | Priority, reminders, snooze, overdue / today / upcoming / completed, campaign and lead links |
| **Analytics** | Computed only from stored data, with date filters: discovered vs saved leads, stage counts, conversion and win rate, leads by industry/location, website opportunity, score distribution, campaign performance, follow-up completion, recent activity; proper empty states; printable |
| **Lead management** | Advanced search/filter/sort/pagination, bulk actions, tags, saved filters, duplicate finder + explicit merge, validated CSV import with preview and error report, CSV and Excel export |
| **Access control** | Optional sign-in with owner / member / viewer roles, throttled login, CSRF, rate limiting, security headers; automatic on any non-local deployment (see [`docs/SECURITY.md`](docs/SECURITY.md)) |

## Requirements

- Python **3.10+**
- At least one discovery provider for searching: a Google Places API (New) key, **or** `OSM_CONTACT_EMAIL` for OpenStreetMap (browsing and CRM work without either)
- Optional: `PAGESPEED_API_KEY` for Lighthouse audits

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # then set GOOGLE_PLACES_API_KEY and/or OSM_CONTACT_EMAIL
python manage.py run
```

The app opens at <http://127.0.0.1:5000>. `python run.py` and `python lead_finder_app.py` still work and do the same thing.

On start-up pending database migrations are applied automatically (`AUTO_MIGRATE=true`).

### Upgrading from the single-file version

Put the new code next to your existing `leads.db` and start the app. The first start migrates your data in place:

- every old lead becomes a *business* + *lead* (status and notes are kept) with its phone numbers as contact details;
- old "already searched" queries still prevent repeat spending;
- your original tables are kept untouched as `legacy_leads` and `legacy_searched` as a backup. Once you are happy you can drop them.

**Back up `leads.db` first** (just copy the file) - migrations are tested but your data is yours.

### Using PostgreSQL

```bash
pip install -r requirements-postgres.txt
# .env
DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/leadfinder
python manage.py migrate
python manage.py run
```

Migrating existing SQLite data into PostgreSQL is not automated (see limitations).

## Commands

| Command | Purpose |
| --- | --- |
| `python manage.py run` | Start the app |
| `python manage.py migrate` | Apply migrations |
| `python manage.py revision -m "msg"` | Autogenerate a migration after editing `leadfinder/models.py` |
| `python manage.py rescore` | Recalculate all lead scores |
| `pytest` | Run all offline tests (mocked external services; see *Testing*) |
| `pytest -m live -v` | Live integration tests; each skips unless its credentials are set |

## Configuration

All settings come from environment variables or `.env`; see [`.env.example`](.env.example). The API key is read only from the environment, never stored in the database or shown in the UI, and is redacted from logs.

## Testing

```bash
pip install -r requirements-dev.txt
pytest                    # offline suite: external services are mocked (about 190 tests)
for f in leadfinder/static/js/*.js; do node --check $f; done   # there is no front-end build step
GOOGLE_PLACES_API_KEY=... OSM_CONTACT_EMAIL=you@example.com PAGESPEED_API_KEY=... pytest -m live -v
```

The default suite uses a fake discovery provider, a fake web (no network) and fake HTTP sessions for OpenStreetMap and PageSpeed. These **mocked tests prove the logic, parsing, error handling and persistence, not that the live services behave identically**. `tests/test_live_integration.py` contains small live checks that are skipped unless credentials are provided.

## Upgrading from the previous release

Start the app; migration `0002_advanced_lead_intelligence` runs automatically. It keeps your data: old pipeline statuses are mapped to the new stages (`called - no answer` → Contacted, `called - not interested` → Lost, `meeting booked` → Interested, others by name), each change is recorded in the lead's history, campaign membership moves to a many-to-many table, and past API usage is back-filled for quotas. Back up `leads.db` first.

## Responsible use

- Discovery uses official APIs under their terms (Google Maps Platform terms; OpenStreetMap usage policy: identified, 1 request/second, ODbL attribution).
- Enrichment and audits read only public pages, honour `robots.txt`, and never log in, fill forms or bypass access controls.
- Contact links are available only for verified or user-entered details and are hidden for leads marked *do not contact*. Comply with the privacy, anti-spam and telemarketing rules that apply to you (for example GDPR/PECR, CAN-SPAM, TCPA, local equivalents) before contacting anyone.
- There is deliberately no bulk-messaging feature. A future messaging integration would have to use official APIs with explicit user authorisation.

## Security notes

Full details: [`docs/SECURITY.md`](docs/SECURITY.md). In short:

- **Local use** (default, `127.0.0.1`): no sign-in, as before. **Any non-local host or `APP_ENV=production`** turns sign-in on (roles: owner / member / viewer; create the first owner with `python manage.py create-user`).
- Production refuses to start with unsafe settings (`python manage.py check` explains them).
- CSRF header + Origin checks on API writes, no CORS, CSP without inline scripts, login throttling, API rate limits (per process), secrets redacted from logs.
- Website audits refuse non-public addresses at every redirect hop; CSV/Excel exports neutralise formula injection; imports are validated and never written to disk.

## Deploying

See [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) (PostgreSQL, migrations, gunicorn, health check `/healthz`, optional `render.yaml`). Nothing is deployed for you.

## Required credentials

| Credential | Needed for | Required? |
| --- | --- | --- |
| `GOOGLE_PLACES_API_KEY` | Google Places discovery | One discovery provider is needed |
| `OSM_CONTACT_EMAIL` | OpenStreetMap discovery (usage policy) | One discovery provider is needed |
| `PAGESPEED_API_KEY` | Lighthouse scores | Optional |
| `SECRET_KEY`, `DATABASE_URL`, `ALLOWED_HOSTS`, `ADMIN_EMAIL`/`ADMIN_PASSWORD` | Production | Production only |

## Project layout

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). The pre-refactor review is in [`docs/INITIAL_AUDIT.md`](docs/INITIAL_AUDIT.md).

## Provider cost and quotas

Each page of results is one request (up to 3 pages / 60 places per category-location search). The Find Leads form shows an estimate and enforces your *Max API requests* cap. Set per-provider monthly limits in **Settings → API quotas** (optionally enforced: searches stop at the limit). Check your own Google billing plan; `MONTHLY_FREE_REQUESTS` is only the default Google limit. OpenStreetMap returns a single capped page (100 places) per search and costs nothing but should be used lightly.
