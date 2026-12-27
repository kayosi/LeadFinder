# Security

This document records the security design of LeadFinder 3.0, the decisions behind it, and what is **not** covered.
Report vulnerabilities privately to the repository owner rather than in a public issue.

## Threat model

LeadFinder stores business contact data and API keys' *effects* (never the keys in the database). It is used either
(a) by one person on their own machine, or (b) by a small team on a server. Attackers considered: other websites open in
the user's browser (CSRF / DNS rebinding), anyone who can reach the server's port, malicious data inside discovered
businesses, websites or imported files (XSS, SSRF, formula injection), and credential guessing.
Out of scope: a compromised server or database host, malicious team *owners*, and DDoS protection (use your platform's).

## Authentication modes

| Mode | When | Behaviour |
| --- | --- | --- |
| **Local owner** | `HOST` is loopback and `APP_ENV` is not production (default) | No sign-in; every request acts as the local owner. Behaviour is unchanged from earlier releases. |
| **Sign-in required** | `APP_ENV=production`, a non-loopback `HOST`, or `AUTH_REQUIRED=true` | Every page and `/api` call needs a session. Public paths: `/login`, `/logout`, `/healthz`, `/static/`. |

`AUTH_REQUIRED=false` can force it off (only sensible behind your own authenticating proxy). In production this is
rejected by the startup guard.

## Roles and authorization

| Role | Can do |
| --- | --- |
| `owner` | Everything, including Settings, scoring, quotas, pipeline stages, maintenance and user management |
| `member` | Work with leads, searches, audits, enrichment, campaigns, follow-ups, import/export |
| `viewer` | Read-only (cannot mutate anything except changing their own password) |

Authorization is enforced centrally in a `before_request` hook (`leadfinder/auth.py`), not per button: owner-only
prefixes are `/api/settings`, `/api/scoring`, `/api/quotas`, `/api/stages`, `/api/maintenance`, `/api/users`. The last
active owner cannot be demoted or disabled. Disabled users lose access on their next request.

## Passwords and sessions

- Passwords: Werkzeug **scrypt** hashes, minimum 12 characters, rejected if common, equal to the email, or trivially repetitive.
- Unknown email and wrong password are indistinguishable (same message, same hashing work via a dummy hash).
- Session: signed Flask cookie, `HttpOnly`, `SameSite=Lax`, `Secure` + `__Host-` prefix over HTTPS, lifetime `SESSION_HOURS` (default 12).
  The session embeds a digest of the password hash, so **changing a password signs out every other session**.
- Login throttling is stored in the database (survives restarts and is shared by all workers):
  `LOGIN_MAX_ATTEMPTS` (5) failures per email and 4x that per IP in `LOGIN_WINDOW_MINUTES` (15).
- First owner: `python manage.py create-user ...` or `ADMIN_EMAIL`/`ADMIN_PASSWORD` at first start (remove the password afterwards; a warning is logged).
- `SECRET_KEY` must be ≥ 32 random characters in production; an ephemeral key is generated otherwise (sessions then reset on restart).

## CSRF, CORS, clickjacking

- Form login uses a per-session CSRF token. All non-GET `/api` calls require the custom `X-Requested-With: LeadFinder` header, which a cross-site form or simple request cannot send, and a present `Origin` header must match the host (403 otherwise).
- **No CORS headers are emitted**: browsers will not let other origins read responses.
- Host header allow-list (`ALLOWED_HOSTS`) blocks DNS-rebinding.
- `X-Frame-Options: DENY` and `frame-ancestors 'none'`.

## Output encoding, XSS, CSP

- The UI builds HTML in JavaScript; every dynamic value passes through `esc()`. Verified in a browser by importing leads, campaigns, tags, tasks, notes and saved filters containing `<img onerror>` payloads: nothing executed and all payloads rendered as text.
- Content-Security-Policy: `default-src 'self'` with **no inline scripts** and no `eval`; plus `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, Permissions-Policy, COOP/CORP, and HSTS when cookies are secure.
- Links from stored data are only rendered when they are `http(s)` (`safeUrl`).
- Exports neutralise spreadsheet formulas (`= + - @` prefixed cells) for CSV and XLSX.

## Injection

All database access uses the SQLAlchemy ORM / bound parameters. The only raw SQL is constants (`SELECT 1`, SQLite PRAGMAs). `LIKE` searches escape `%` and `_`. Tests send injection strings to every filter and expect inert behaviour (never a 500).

## Input validation and uploads

- Every JSON field is validated (`leadfinder/validation.py`): type, range, length, enumerations; errors are 422 with a clear message.
- CSV import: size cap (`IMPORT_MAX_BYTES`, 5 MB), row cap (`IMPORT_MAX_ROWS`, 5000), request body cap (`MAX_CONTENT_LENGTH`), rejects binary/NUL/zip/PDF content, UTF-8 then cp1252 decoding, per-row validation, **nothing is written to disk and the filename is never used**. A dry-run preview is available before anything is saved; imported contact data is stored as *user provided*, never *verified*.
- Website audits and enrichment fetch only public `http(s)` URLs, block loopback/private/link-local addresses at every redirect hop (SSRF), cap response sizes, apply timeouts and obey `robots.txt`.

## Rate limiting

A sliding-window limiter returns 429 with `Retry-After`: `RATE_LIMIT_PER_MINUTE` (600) for `/api`, and a stricter `HEAVY_RATE_LIMIT_PER_MINUTE` (20) for search, audit, enrichment, bulk, import and merge endpoints.
**Caveat:** this limiter is in memory, per worker process. The recommended deployment runs one worker (see DEPLOYMENT.md); with several workers the effective limit multiplies. Login throttling is DB-backed and unaffected. Put a WAF/edge limiter in front for internet-scale protection.

## Secrets and logging

- Provider keys come only from the environment; they are never stored in the database, rendered in a page, or sent to the browser. `/api/settings` exposes only a boolean "configured".
- Log output passes a redaction filter (API keys, `key=` query parameters, `X-Goog-Api-Key`, the secret key and admin password). Job failure messages are redacted before they are stored and shown.
- Passwords and session cookies are never logged. Unhandled errors return a generic message with a request id; stack traces stay in server logs.
- `Cache-Control: no-store` on API responses, the login page and downloads.

## Database

SQLite by default (single file; protect it with file permissions and back it up). PostgreSQL is recommended for any shared deployment. Use a dedicated least-privilege database role; `DATABASE_URL` may contain credentials, so keep it in the platform's secret store. The app creates schema only through Alembic migrations.

## Production start-up guard

With `APP_ENV=production`, the app refuses to start unless: `SECRET_KEY` is ≥ 32 chars and set, authentication is on, secure cookies are on, the database is not SQLite, and `ALLOWED_HOSTS` is set. `python manage.py check` prints the same findings.

## Compliance responsibilities

LeadFinder only stores what the provider APIs return, what public pages expose, and what you type or import. There is no bulk messaging feature: outreach is manual. You are responsible for lawful use (GDPR/PECR, CAN-SPAM, TCPA, local rules), for honouring opt-outs (use *Do not contact*), and for data-retention/erasure requests (deleting a lead removes its contacts, interactions and audits).

## Known limitations

- No MFA / SSO; no password-reset email flow (an owner can reset via `manage.py create-user`).
- The API rate limiter is per process (above). Job execution is in-process (single instance).
- No at-rest encryption beyond what the database host provides.
- No audit log of administrative actions beyond application logs and each lead's activity history.
- Dependencies are pinned in `requirements.lock` but no automated vulnerability scanning is wired in; run `pip-audit` in CI.
