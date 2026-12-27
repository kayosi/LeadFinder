# Deployment

Nothing in this repository deploys itself. These are instructions for you to follow. Local development stays a
one-liner (`pip install -r requirements.txt && python run.py`).

## 1. What production needs

| Need | Why |
| --- | --- |
| Python 3.10+ | runtime |
| PostgreSQL 13+ | SQLite is refused in production |
| HTTPS in front (reverse proxy / platform) | secure cookies, HSTS |
| **One** web process, several threads | background jobs and the API rate limiter live in-process |
| Persistent database, backups | your leads |

Install: `pip install -r requirements-prod.txt` (includes gunicorn and `psycopg[binary]`). For exact tested versions use `requirements.lock` plus gunicorn and psycopg.

## 2. Environment variables

Required in production:

| Variable | Example / notes |
| --- | --- |
| `APP_ENV` | `production` |
| `SECRET_KEY` | ≥ 32 random chars: `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `DATABASE_URL` | `postgresql+psycopg://user:pass@host:5432/leadfinder` (platform URLs beginning `postgres://` or `postgresql://` are rewritten to the psycopg driver automatically) |
| `ALLOWED_HOSTS` | `leads.example.com` |
| `TRUST_PROXY` | `1` when behind exactly one proxy (Render, Heroku, nginx). Never set when exposed directly. |
| `ADMIN_EMAIL` + `ADMIN_PASSWORD` | creates the first owner at start (then delete `ADMIN_PASSWORD`), or use `manage.py create-user` |

Provider credentials (set only what you use): `GOOGLE_PLACES_API_KEY` (Places API (New), billing enabled), `OSM_CONTACT_EMAIL` (OpenStreetMap policy requires a real contact), `PAGESPEED_API_KEY` (optional). Everything else is in `.env.example` with defaults (`LOG_FORMAT=json` recommended, `AUTO_MIGRATE=false` so migrations run as an explicit step).

## 3. Database and migrations

```bash
export DATABASE_URL=postgresql+psycopg://...
python manage.py migrate        # applies Alembic migrations 0001 -> 0003
python manage.py check          # prints any unsafe production settings (exit code 1 if any)
python manage.py create-user --email you@example.com --name You --role owner   # prompts for the password
```

Migrations are idempotent and safe to re-run. **Back up before upgrading** (`pg_dump` / copy `leads.db`). To roll back one step: `alembic downgrade -1` (0003 only adds tables and indexes, so it is safe to reverse). PostgreSQL support is implemented but **has not been run against a live PostgreSQL server in this release's test environment**: rehearse on a staging database first.

## 4. Start command

```bash
gunicorn 'wsgi:app' --workers 1 --threads 8 --timeout 120 --access-logfile - --bind 0.0.0.0:${PORT:-8000}
```

Why one worker: job state is in the database but jobs execute in an in-process thread pool, and the in-memory rate limiter is per process. Scale vertically with `--threads` / `JOB_WORKERS`. Imports of 5,000 rows take ~20 s, hence `--timeout 120`.

## 5. Health check and logging

`GET /healthz` (public, no secrets) returns `{"status":"ok","version":"3.0.0","database":"ok"}` with HTTP 200, or 503 when the database cannot be reached. Point your load balancer / platform health check at it.
Logs go to stdout; `LOG_FORMAT=json` emits one JSON object per line, with API keys redacted.

## 6. Render (optional)

`render.yaml` is a Blueprint: a Python web service (`starter` plan, one instance, `preDeployCommand: python manage.py migrate`, health check `/healthz`) plus a managed PostgreSQL database; `SECRET_KEY` is generated. Steps: push to your own GitHub repo → Render dashboard → *New → Blueprint* → fill the `sync: false` variables (`ALLOWED_HOSTS`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, API keys) → apply. Both resources are paid; free web instances sleep and lose in-process jobs. Check plan names/prices in Render's dashboard, they change.

## 7. Operations

- **Backups:** daily `pg_dump`; test a restore.
- **Updating:** deploy new code → `python manage.py migrate` → restart. Running jobs are marked *interrupted* on restart; re-run them (completed items are already saved).
- **Rotating `SECRET_KEY`:** signs everyone out; harmless otherwise.
- **Rotating provider keys:** change the environment variable, restart.
- **Resetting a password:** `python manage.py create-user --email ...` for an existing user sets a new password.
- **Reverse proxy (nginx) example:** forward `Host`, `X-Forwarded-For`, `X-Forwarded-Proto`; terminate TLS; set `client_max_body_size 6m`.
