# LeadFinder features

Every feature below is implemented and covered by tests unless marked **Limitation**. "Mocked" means tested against fake external services; see the README *Testing* section.

## 1. Discovery

- **Providers**: Google Places (New) and OpenStreetMap (Nominatim geocoding + Overpass). Add another provider by implementing `DiscoveryProvider` and registering it in `providers/__init__.py`.
- **Filters**: industry (suggests categories), categories (several), country, region, cities (several), custom locations, radius around a lat/lng, keywords, website availability (any / no website / social only / has website / no site or social only), business status.
- **Pagination**: Google follows page tokens up to your request cap; OSM returns one page (max 100).
- **Estimates and quotas**: the form shows searches and worst-case requests before you run. Settings → *API quotas* sets monthly limits per provider; with *enforce* on, a run stops when the limit is reached and new runs are refused. Usage is recorded per request.
- **Progress, cancel, retries**: runs as a background job with progress and a Cancel button. Providers retry timeouts / 429 / 5xx with back-off; 4xx are not retried.
- **History and saved results**: every search is stored with filters, counts and outcome. *Results* re-opens exactly what that search found; *Reuse* loads its settings back into the form.
- **Duplicates**: the same place never creates a second lead (provider ID), and the same company arriving under a different ID is merged (normalised name + phone / address). Re-discovery refreshes facts but never overwrites your CRM data. Already-run searches are skipped unless you tick *Re-run*.
- **Limitation**: OSM coverage and tagging vary by region; it needs a category it can map to OSM tags (a clear message appears otherwise).

## 2. Enrichment

Fields: name, industry, address, country, city, phone, website, public emails, public social profiles, description, data source, last verified date.

Each detail has a state: **verified** (published by the business or the provider), **user_provided**, **inferred** (e.g. a phone number found only in page text), or **unavailable** (checked, not found). Inferred details are shown but are never used for click-to-contact. LeadFinder does not guess emails (no `info@` patterns), buy lists or scrape private sources.

Enrichment reads the home page and at most one contact page, honours `robots.txt`, uses the SSRF-guarded fetcher, and records what it found per run. Disable email collection with `ENRICH_COLLECT_EMAILS=false`.

## 3. Website auditing

Real measurements only; if a check cannot be performed its result is *unknown*, not a failure.

- Accessibility of the site and HTTP status, redirects, HTTPS and **TLS certificate validity / expiry**
- Mobile viewport, response time and page weight (measured by the fetch)
- Title, meta description, H1, canonical, Open Graph, structured data, `lang`
- Basic accessibility: image alt text, form labels, link names
- Broken-link sampling (default 12 links, robots-aware; 401/403/429 count as *unverified*, not broken)
- Optional **Lighthouse via the PageSpeed Insights API** (tick *Include PageSpeed*). Its performance / accessibility / SEO scores replace the markup estimates and are labelled with their source. A PSI failure is reported and never replaced with invented numbers.
- Classification: **No website / Website inaccessible / Technical issues / Needs improvement / Strong online presence / Not yet audited**
- Every audit is stored; the lead's *Website* tab shows the history.

**Limitation**: checks are markup- and header-based. They are not a substitute for a full Lighthouse run or a manual review, and JavaScript-rendered content is not executed.

## 4. Opportunity score

0-100 estimate of how much a business could benefit from web-presence services based on collected evidence. Shown with category (High / Medium / Low / Needs more data), reasons, per-factor evidence and points, suggested services and a data-confidence level.

- Factors and weights are editable in Settings (turn factors off, change weights and thresholds, set the minimum confidence). Saving recalculates every lead.
- Missing information never counts as bad quality. Unknown factors add nothing and lower confidence; leads with too little data are labelled *Needs more data*.
- It does **not** predict whether the business will buy, and the UI says so.

## 5. CRM

- Profile drawer: overview, score explanation, website audits, activity, follow-ups; provenance badges on contact details.
- Edit business details (labelled *entered by you*), notes, tags, priority (low / normal / high / urgent), pipeline stage, **do-not-contact**.
- Pipeline: New → Qualified → Contacted → Interested → Proposal → Won / Lost by default. Settings lets you rename, recolour, reorder, add and delete stages (deleting asks where to move leads; at least one open, one won and one lost stage must remain).
- Interactions (call, email, WhatsApp, SMS, meeting, visit, social, note) with outcome and optional campaign link. Stage changes are logged automatically.
- List: search, filter (stage, priority, web presence, website, campaign, tag, location, niche, minimum score, has contactable phone / email), sort, paginate.
- Bulk: set stage, set priority, add tag, add / remove from campaign, enrich, audit, analyze, export selected, delete (with confirmation).
- Delete asks for confirmation and states what will be removed.

## 6. Campaigns

Create / edit / delete (confirmation), status, description, target industries and locations, add / remove leads (from All Leads, search results, or the campaign), outreach state per lead (not contacted / contacted / responded / converted / declined), attempts, last attempt, contact / response / conversion rates, open follow-ups.

Click-to-contact (Call, SMS, WhatsApp, Email, social link) uses **verified or user-entered** details only, is hidden for do-not-contact leads, and afterwards opens a pre-filled *Record what happened* form. Logging a call or email counts an attempt; a real response outcome marks the lead responded or declined. Conversion is always an explicit action; it can optionally also move the lead to the Won stage.

**Not included, on purpose**: automatic or bulk sending. Any future messaging integration must use official APIs with explicit user authorisation.

## 7. Follow-ups

Title, notes, due date, reminder time, priority, lead and campaign links. Views: open, reminders, overdue, due today, upcoming, completed. Snooze or dismiss reminders. **A task is only completed by an explicit action** (*Mark done*, with an optional outcome note, which is logged to the lead's history); logging calls, changing stages or editing the task never completes it. The API rejects non-boolean `completed` values. Completed tasks can be reopened.

Reminders are in-app: a banner appears on every page while LeadFinder is open. There are no emails or push notifications.

## 8. Workflow

Find Leads → review saved results → *Analyze selected* (enrich → audit → score) → mark qualified / add to campaign → contact manually → record the interaction → schedule follow-ups → record conversion. The lead profile shows a checklist of the next step.

## 9. Analytics

Everything is computed from stored rows; nothing is estimated. Date range presets (all time, 7/30/90 days, year to date, custom from/to) filter by: lead creation (saved leads, stages, industry, location, scores), first-seen date (businesses discovered), due date (follow-ups) and activity date. Campaign totals are all-time and labelled as such. Charts have text alternatives and an empty state; the page prints cleanly.

## 10. Lead management

Search and multi-field filters, sorting, pagination, bulk actions (stage, priority, tags, campaign, enrich, audit, analyze, export, delete), **saved filters**, **duplicate finder** (same phone / email / website / name+city) with an explicit, lossless **merge**, **CSV import** (preview, per-row validation, duplicate handling skip/update-empty-fields, downloadable error report), **CSV and Excel export** that respect the current filters.

## 11. Access control and administration

Optional sign-in (automatic outside localhost), roles owner/member/viewer, user management in Settings (owners), password change that signs out other sessions, `manage.py create-user`.

## 12. Data, privacy and safety

- SQLite by default; schema managed by Alembic; PostgreSQL supported (not exercised against a live server in this release's tests, see docs/DEPLOYMENT.md).
- Local mode has no login (loopback only); any other deployment requires sign-in.
- CSRF header and Origin checks on API writes, Host allow-list, SSRF-guarded fetches (every redirect hop), CSV/XLSX formula neutralisation, secrets redacted from logs. See docs/SECURITY.md.
