# Initial Audit (pre-refactor)

Audit of the repository as cloned (`kayosi/LeadFinder`, 6 tracked files). Findings come from reading the code, not the README.

## Inventory

| File | Lines | Role |
| --- | --- | --- |
| `lead_finder_app.py` | 331 | Entire app: config constants, SQLite, Google call, routes, embedded HTML/CSS/JS |
| `run.py` | 10 | Launcher; falls back to `_local_shims` if Flask/requests are missing |
| `_local_shims/flask.py` | 124 | Stdlib re-implementation of a Flask subset |
| `_local_shims/requests.py` | 27 | Stdlib `requests.post` only |
| `README.md`, `.gitignore` | - | Docs / ignore rules |

No tests, no `requirements.txt`, no `.env.example`, no migrations, no CI.

## How it actually works

- **Data**: SQLite `leads.db` with two tables. `leads` (PK `place_id`, name, niche, area, address, phone, intl_phone, website, website_status, rating, review_count, maps_link, status, notes) and `searched(query PK)`.
- **Discovery**: `POST /api/start` builds `"{niche} in {area}"` queries and starts a daemon thread (`run_job`) calling Places API (New) `places:searchText`, up to `MAX_PAGES=3`, `pageSize=20`, with `time.sleep(2)` between pages.
- **Classification**: `classify(url)` -> `no_website` / `social_only` / `has_website` by host suffix match against a social-domain tuple.
- **CRM**: per-lead `status` (6 fixed values) and free-text `notes`, saved by `POST /api/lead/<pid>`.
- **Export**: `/export.csv` with the same filters as the list.
- **UI**: one HTML string `PAGE` in Python; state/city picker for four US states (TX, FL, GA, AZ) and 12 niches hardcoded.

## Findings

### Bugs
1. **Job state is a module-level dict mutated from a thread** and from request handlers with no lock. `start()` checks `job["running"]` then spawns a thread; two quick requests can both pass the check (race).
2. **`run_job` returns early on API error / request limit without marking the query as searched** (fine) but also leaves `job["done"]` stale, so the progress bar never reaches the real position.
3. **`api key` is read at `start()` and again in the thread** from `os.environ`; if unset in between, `X-Goog-Api-Key: None` is sent.
4. **Pagination wait is a fixed 2 s sleep, no retries**; HTTP 429/5xx abort the whole job. No backoff, no distinction between retryable and fatal errors.
5. **`INSERT OR IGNORE` on `place_id` means re-discovery never updates** rating, phone, website or status changes. Data goes stale and a business that adds a website stays classified `no_website`.
6. **Duplicate businesses**: dedup is only by Google `place_id`. The same business found via different providers or a changed place id would be duplicated; niche/area of the first query wins silently.
7. **`int(d["max_requests"])` / `d["niches"]` / `d["areas"]` raise `KeyError`/`ValueError`/`TypeError`** (HTTP 500) on missing or malformed JSON. `request.get_json()` returning `None` crashes.
8. **`query_leads` `int(args.get("min_reviews"))`** raises on non-numeric input (500). `LIMIT 2000` is hard-coded with no pagination.
9. **LIKE search does not escape `%` and `_`.**
10. **`update_lead` accepts any `status` string** (not validated against `STATUSES`) and does not 404 for an unknown id. Missing JSON keys cause a 500.
11. **Phone filter `phone != ''`** misses rows where `phone` is NULL.
12. **WhatsApp link** is built from `intl_phone` digits client-side with no validation.
13. **Frontend polls `loadLeads()` every 1.5 s during a job**, re-rendering the whole table and discarding any note the user is typing.
14. **Frontend `fetch` calls never check `response.ok`**; failures are silent. `save()` has no error feedback.
15. `h3`/state `<select>` options built with unescaped `${s}`; `href="${wa}"` is not escaped (low risk, derived from digits).

### Security
- **No authentication and no CSRF protection.** Acceptable on `127.0.0.1` only, but the app has no guard if bound elsewhere.
- API key is read from the environment (good) but may leak via `r.text[:200]` error messages shown in the UI if Google echoes request details; no log redaction exists.
- `target="_blank"` links lack `rel="noopener noreferrer"`.
- Website URLs from Google are rendered as `href` without scheme validation (`javascript:` unlikely from Google but unchecked).
- No input length limits; a request can queue an unbounded number of searches (bounded only by `max_requests`, which is user-supplied).

### Architecture
- Everything in one module: config, data access, provider call, business rules, routes and a 110-line HTML string.
- Raw SQL with no models, migrations, foreign keys, indexes (other than PK) or timestamps. Schema changes would silently require manual edits (`CREATE TABLE IF NOT EXISTS`).
- No transactions around multi-step writes beyond implicit `with db()` commits; a connection is opened per call.
- Background processing is an unmanaged daemon thread; progress is lost on restart, nothing is persisted.
- No logging at all.
- Shims double the maintenance surface and cannot support anything beyond the current routes.

### Hardcoded limitations
- Geography limited to 4 US states and ~50 US cities; the UI forces `City, ST` style areas.
- `NICHES` is a hardcoded list; `STATUSES` hardcoded and duplicated between server and client.
- Free-tier warning hardcodes "1,000 free requests/month".
- No radius, region, country, language, keyword or business-status controls.

### Missing capabilities versus the stated product direction
- No campaigns, activities/timeline, follow-up tasks, website audits, lead scoring, analytics, settings, or users.
- No contact detail model (one phone, no email).
- No search history beyond a bare `searched(query)` set.
- No tests, no CI, no dependency manifest.

### README accuracy
README is broadly accurate about features that exist. Corrections: it says "Python 3.9+" without any verification; says leads "never lost between runs" (true) but omits that re-searching never refreshes data (finding 5).

## What must be preserved
- Existing `leads.db` rows (leads + searched queries), including `status` and `notes`.
- Google Places (New) Text Search with the same field mask.
- Website classification rules and social-domain list.
- Filters (website status, min reviews, has phone, text search) and CSV export.
- The six lead statuses.
