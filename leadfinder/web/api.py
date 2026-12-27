"""JSON API. Every mutating route runs in one transaction via Database.session()."""
from __future__ import annotations

import csv
import io
import logging

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from .. import __version__
from ..errors import Conflict, NotFound, ProviderNotConfigured, ValidationError
from ..models import SavedFilter
from ..models import (ACTIVITY_TYPES, CAMPAIGN_STATUSES, CHANNELS, CONTACT_KINDS, MEMBER_STATES, OUTCOMES, PRIORITIES, SOCIAL_KINDS,
                      STAGE_KINDS, WEB_PRESENCE, WEBSITE_STATUSES, Business, Campaign, Job, Lead, SearchHistory, SearchResult,
                      Tag, WebsiteAudit)
from ..services import analytics as analytics_svc
from ..services import audits as audits_svc
from ..services import campaigns as campaigns_svc
from ..services import discovery as discovery_svc
from ..services import duplicates as duplicates_svc
from ..services import transfer as transfer_svc
from ..services import enrichment as enrichment_svc
from ..services import leads as leads_svc
from ..services import pipeline as pipeline_svc
from ..services import quota as quota_svc
from ..services import scoring as scoring_svc
from ..services import settings as settings_svc
from ..services import tasks as tasks_svc
from ..services import workflow as workflow_svc
from ..services.catalog import COUNTRIES, INDUSTRIES
from ..util import iso, utcnow
from ..validation import get_bool, get_choice, get_int, get_int_list, get_str, require_json

bp = Blueprint("api", __name__)
log = logging.getLogger(__name__)


def ctx():
    return current_app.extensions["lf"]


def body() -> dict:
    return require_json(request.get_json(silent=True))


def serialize_job(j: Job) -> dict:
    return {"id": j.id, "kind": j.kind, "status": j.status, "total": j.total, "done": j.done, "message": j.message,
            "result": j.result or {}, "cancel_requested": j.cancel_requested, "created_at": iso(j.created_at),
            "finished_at": iso(j.finished_at)}


# ---- meta -------------------------------------------------------------------
@bp.get("/meta")
def meta():
    c = ctx()
    with c.db.session() as s:
        camps = [{"id": x.id, "name": x.name, "status": x.status} for x in s.scalars(select(Campaign).order_by(Campaign.name))]
        return jsonify(
            stages=pipeline_svc.list_stages(s), stage_kinds=STAGE_KINDS, stage_colors=pipeline_svc.COLORS, priorities=PRIORITIES,
            channels=CHANNELS, outcomes=OUTCOMES, member_states=MEMBER_STATES, contact_kinds=CONTACT_KINDS, social_kinds=SOCIAL_KINDS,
            website_statuses=WEBSITE_STATUSES, web_presence=audits_svc.CLASSIFICATION_LABELS, activity_types=ACTIVITY_TYPES,
            campaign_statuses=CAMPAIGN_STATUSES, industries=INDUSTRIES, countries=COUNTRIES, providers=c.providers.describe(),
            campaigns=camps, settings=settings_svc.get_all(s), website_filters=discovery_svc.WEBSITE_FILTERS,
            business_status_filters=discovery_svc.BUSINESS_STATUS_FILTERS, quotas=quota_svc.limits(s, c.config),
            scoring={"config": scoring_svc.get_config(s), "factors": {k: {"label": v["label"], "help": v["help"], "default": v["weight"]}
                                                                    for k, v in scoring_svc.FACTORS.items()}},
            pagespeed_key_configured=bool(c.config.pagespeed_api_key), enrich_collect_emails=c.config.enrich_collect_emails)


# ---- dashboards -------------------------------------------------------------
@bp.get("/overview")
def overview():
    with ctx().db.session() as s:
        data = analytics_svc.overview(s)
        recent = s.scalars(select(SearchHistory).order_by(SearchHistory.id.desc()).limit(5)).all()
        data["recent_searches"] = [serialize_search(h) for h in recent]
        data["top_leads"] = leads_svc.list_leads(s, {"sort": "score", "per_page": "5", "status": pipeline_svc.default_key(s)})["items"]
        data["due_tasks"] = tasks_svc.list_tasks(s, "today")[:5]
        data["task_counts"] = tasks_svc.counts(s)
    return jsonify(data)


@bp.get("/analytics")
def analytics():
    c = ctx()
    start, end_x, meta = analytics_svc.parse_range(request.args)
    with c.db.session() as s:
        return jsonify(analytics_svc.analytics(s, c.config, start, end_x, meta))


# ---- discovery --------------------------------------------------------------
def serialize_search(h: SearchHistory) -> dict:
    return {"id": h.id, "provider": h.provider, "query_text": h.query_text, "category": h.category, "industry": h.industry,
            "country": h.country, "region": h.region, "city": h.city, "custom_location": h.custom_location,
            "radius_m": h.radius_m, "keywords": h.keywords, "website_filter": h.website_filter,
            "business_status_filter": h.business_status_filter, "status": h.status, "pages": h.pages,
            "requests_used": h.requests_used, "results_found": h.results_found, "new_businesses": h.new_businesses,
            "updated_businesses": h.updated_businesses, "error": h.error, "created_at": iso(h.created_at),
            "finished_at": iso(h.finished_at), "job_id": h.job_id}


@bp.post("/search/estimate")
def search_estimate():
    c = ctx()
    return jsonify(discovery_svc.estimate(c.db, c.providers, c.config, discovery_svc.parse_search_request(body())))


@bp.post("/search")
def search_start():
    c = ctx()
    req = discovery_svc.parse_search_request(body())
    provider = c.providers.get(req["provider"])
    discovery_svc.check_provider_supports(provider, req)
    if not provider.is_configured():
        raise ProviderNotConfigured("This provider is not configured. " + (
            "Set GOOGLE_PLACES_API_KEY in your environment or .env file." if provider.name == "google_places"
            else "Set OSM_CONTACT_EMAIL in your environment or .env file."))
    if c.jobs.has_active("search"):
        raise Conflict("A search is already running. Wait for it to finish or cancel it.")
    est = discovery_svc.estimate(c.db, c.providers, c.config, req)
    if est["blocked"]:
        raise Conflict("This search would exceed the monthly API request limit you set for this provider "
                       f"({est['used_this_month']} of {est['monthly_limit']} used). Raise the limit in Settings or reduce the search.")
    if req["campaign_id"]:
        with c.db.session() as s:
            if not s.get(Campaign, req["campaign_id"]):
                raise ValidationError("Campaign does not exist.")
    job_id = c.jobs.submit("search", req, lambda jc, p: discovery_svc.run_search_job(c.db, c.providers, c.config, jc, p),
                           total=len(discovery_svc.expand_searches(req)))
    return jsonify(job_id=job_id), 202


@bp.get("/jobs/<int:job_id>")
def job_status(job_id):
    with ctx().db.session() as s:
        j = s.get(Job, job_id)
        if not j:
            raise NotFound("Job not found.")
        return jsonify(serialize_job(j))


@bp.get("/jobs")
def jobs_active():
    kind = request.args.get("kind")
    with ctx().db.session() as s:
        q = select(Job).where(Job.status.in_(["queued", "running"]))
        if kind:
            q = q.where(Job.kind.in_(kind.split(",")))
        return jsonify(items=[serialize_job(j) for j in s.scalars(q.order_by(Job.id.desc()))])


@bp.post("/jobs/<int:job_id>/cancel")
def job_cancel(job_id):
    with ctx().db.session() as s:
        j = s.get(Job, job_id)
        if not j:
            raise NotFound("Job not found.")
        if j.status in ("queued", "running"):
            j.cancel_requested = True
        return jsonify(serialize_job(j))


@bp.get("/searches")
def searches():
    limit = get_int(request.args, "limit", default=25, min_value=1, max_value=200)
    with ctx().db.session() as s:
        rows = s.scalars(select(SearchHistory).order_by(SearchHistory.id.desc()).limit(limit)).all()
        return jsonify(items=[serialize_search(h) for h in rows])


@bp.get("/searches/<int:search_id>/results")
def search_results(search_id):
    page = get_int(request.args, "page", default=1, min_value=1)
    per = get_int(request.args, "per_page", default=50, min_value=1, max_value=200)
    with ctx().db.session() as s:
        h = s.get(SearchHistory, search_id)
        if not h:
            raise NotFound("Search not found.")
        total = s.scalar(select(func.count(SearchResult.id)).where(SearchResult.search_id == search_id))
        rows = s.scalars(select(SearchResult).where(SearchResult.search_id == search_id).order_by(SearchResult.id)
                         .limit(per).offset((page - 1) * per)).all()
        stages = leads_svc.stage_map(s)
        items = []
        for r in rows:
            if r.business.lead:
                d = leads_svc.serialize_lead(r.business.lead, stages=stages)
                d["is_new"] = r.is_new
                items.append(d)
        return jsonify(search=serialize_search(h), items=items, total=total, page=page, per_page=per)


# ---- leads ------------------------------------------------------------------
@bp.get("/leads")
def leads_list():
    with ctx().db.session() as s:
        return jsonify(leads_svc.list_leads(s, request.args))


@bp.get("/leads/facets")
def leads_facets():
    with ctx().db.session() as s:
        def distinct(col):
            return [r[0] for r in s.execute(select(col).where(col.is_not(None)).distinct().order_by(col).limit(300))]
        return jsonify(countries=distinct(Business.country), cities=distinct(Business.city), niches=distinct(Lead.niche),
                       industries=distinct(Business.industry), tags=[t for (t,) in s.execute(select(Tag.name).order_by(Tag.name))])


@bp.get("/leads/<int:lead_id>")
def lead_get(lead_id):
    with ctx().db.session() as s:
        return jsonify(leads_svc.detail(s, leads_svc.get_lead(s, lead_id)))


@bp.patch("/leads/<int:lead_id>")
def lead_patch(lead_id):
    data = body()
    with ctx().db.session() as s:
        lead = leads_svc.update_lead(s, leads_svc.get_lead(s, lead_id), data)
        s.flush()
        return jsonify(leads_svc.detail(s, lead))


@bp.delete("/leads/<int:lead_id>")
def lead_delete(lead_id):
    with ctx().db.session() as s:
        s.delete(leads_svc.get_lead(s, lead_id).business)
    return jsonify(ok=True)


def _business_ids(s, lead_ids):
    return [b for (b,) in s.execute(select(Lead.business_id).where(Lead.id.in_(lead_ids)))]


@bp.post("/leads/bulk")
def leads_bulk():
    d = body()
    ids = get_int_list(d, "ids")
    action = get_choice(d, "action", ["update", "delete", "audit", "enrich", "analyze", "add_to_campaign", "remove_from_campaign"], required=True)
    c = ctx()
    if action in ("audit", "enrich", "analyze"):
        with c.db.session() as s:
            bids = _business_ids(s, ids)
            if action == "audit":
                bids = [b for (b,) in s.execute(select(Business.id).where(Business.id.in_(bids), Business.website_status == "has_website"))]
        if not bids:
            raise ValidationError("None of the selected leads has a website of its own to audit." if action == "audit" else "No matching leads.")
        return jsonify(job_id=_start_job(action, bids, get_bool(d, "psi"))), 202
    with c.db.session() as s:
        if action == "delete":
            n = leads_svc.bulk_delete(s, ids)
        elif action in ("add_to_campaign", "remove_from_campaign"):
            cid = get_int(d, "campaign_id", required=True, min_value=1)
            n = (campaigns_svc.add_leads if action == "add_to_campaign" else campaigns_svc.remove_leads)(s, cid, ids)
        else:
            changes = {k: d[k] for k in ("status", "priority", "add_tags") if k in d}
            if not changes:
                raise ValidationError("Provide 'status', 'priority' and/or 'add_tags' to update.")
            n = leads_svc.bulk_update(s, ids, changes)
    return jsonify(affected=n)


@bp.post("/leads/<int:lead_id>/activities")
def lead_activity(lead_id):
    data = body()
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        a = leads_svc.create_activity(s, lead, data)
        s.flush()
        return jsonify(leads_svc.serialize_activity(a)), 201


@bp.post("/leads/<int:lead_id>/tasks")
def lead_task(lead_id):
    data = body()
    with ctx().db.session() as s:
        t = leads_svc.create_task(s, leads_svc.get_lead(s, lead_id), data)
        s.flush()
        return jsonify(leads_svc.serialize_task(t)), 201


@bp.post("/leads/<int:lead_id>/contacts")
def lead_contact_add(lead_id):
    data = body()
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        leads_svc.add_contact(s, lead, data)
        s.flush()
        return jsonify(leads_svc.detail(s, lead)), 201


@bp.delete("/leads/<int:lead_id>/contacts/<int:contact_id>")
def lead_contact_delete(lead_id, contact_id):
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        leads_svc.delete_contact(s, lead, contact_id)
        return jsonify(leads_svc.detail(s, lead))


@bp.post("/leads/<int:lead_id>/audit")
def lead_audit(lead_id):
    d = request.get_json(silent=True) or {}
    c = ctx()
    with c.db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        audit = audits_svc.audit_business(s, lead.business, c.config, psi=get_bool(d, "psi"))
        s.flush()
        return jsonify(audit=leads_svc.serialize_audit(audit), lead=leads_svc.detail(s, lead))


@bp.post("/leads/<int:lead_id>/enrich")
def lead_enrich(lead_id):
    c = ctx()
    with c.db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        run = enrichment_svc.enrich_business(s, lead.business, c.config)
        s.flush()
        return jsonify(run={"found": run.found, "notes": run.notes, "sources": run.sources}, lead=leads_svc.detail(s, lead))


@bp.get("/leads/<int:lead_id>/audits/<int:audit_id>")
def lead_audit_get(lead_id, audit_id):
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        a = s.get(WebsiteAudit, audit_id)
        if not a or a.business_id != lead.business_id:
            raise NotFound("Audit not found.")
        return jsonify(leads_svc.serialize_audit(a))


@bp.post("/leads/<int:lead_id>/rescore")
def lead_rescore(lead_id):
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        scoring_svc.rescore_lead(s, lead)
        s.flush()
        return jsonify(leads_svc.detail(s, lead))


@bp.get("/export.csv")
def export_csv_api():
    return export_csv()


def export_csv():
    with ctx().db.session() as s:
        rows = leads_svc.list_leads(s, request.args, paginate=False)["items"]
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=leads_svc.EXPORT_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: leads_svc.csv_safe(v) for k, v in leads_svc.export_row(r).items()})
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=leads.csv"})


@bp.get("/export.xlsx")
def export_xlsx_api():
    with ctx().db.session() as s:
        rows = leads_svc.list_leads(s, request.args, paginate=False)["items"]
    data = transfer_svc.xlsx_bytes(rows)
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=leads.xlsx"})


# ---- duplicates, import ------------------------------------------------------
@bp.get("/leads/duplicates")
def leads_duplicates():
    with ctx().db.session() as s:
        return jsonify(groups=duplicates_svc.find_groups(s))


@bp.post("/leads/merge")
def leads_merge():
    d = body()
    keep = get_int(d, "keep_id", required=True, min_value=1)
    ids = get_int_list(d, "merge_ids")
    with ctx().db.session() as s:
        return jsonify(duplicates_svc.merge_leads(s, keep, ids))


def _import_file():
    f = request.files.get("file")
    if f is None:
        raise ValidationError("Choose a CSV file to import.")
    raw = f.read(ctx().config.import_max_bytes + 1)
    _, rows, unmapped = transfer_svc.parse_csv(raw, ctx().config)
    mode = get_choice(request.form, "on_duplicate", ["skip", "update"], default="skip")
    return rows, unmapped, mode


@bp.post("/leads/import")
def leads_import():
    rows, unmapped, mode = _import_file()
    dry = get_bool(request.form, "dry_run")
    with ctx().db.session() as s:
        planned = transfer_svc.plan(s, rows, mode)
        result = None if dry else transfer_svc.commit(s, planned)
        report = transfer_svc.error_report_csv(planned) if any(i["action"] != "new" for i in planned["items"]) else ""
    return jsonify(preview=dry, result=result, unmapped_columns=unmapped, error_report=report,
                   **transfer_svc.public_plan(planned))


# ---- saved filters -----------------------------------------------------------
_FILTER_KEYS_MAX = 30


def _clean_query(q) -> dict:
    if not isinstance(q, dict) or len(q) > _FILTER_KEYS_MAX:
        raise ValidationError("'query' must be an object of filter values.")
    return {str(k)[:40]: str(v)[:200] for k, v in q.items() if v not in (None, "", "all") and k not in ("page", "per_page")}


@bp.get("/saved-filters")
def saved_filters_list():
    with ctx().db.session() as s:
        rows = s.scalars(select(SavedFilter).order_by(SavedFilter.name)).all()
        return jsonify(items=[{"id": r.id, "name": r.name, "query": r.query} for r in rows])


@bp.post("/saved-filters")
def saved_filters_create():
    d = body()
    name = get_str(d, "name", required=True, max_len=80)
    q = _clean_query(d.get("query", {}))
    with ctx().db.session() as s:
        if s.scalar(select(SavedFilter).where(func.lower(SavedFilter.name) == name.lower())):
            raise Conflict("A saved filter with that name already exists.")
        f = SavedFilter(name=name, query=q)
        s.add(f)
        s.flush()
        return jsonify(id=f.id, name=f.name, query=f.query), 201


@bp.delete("/saved-filters/<int:fid>")
def saved_filters_delete(fid):
    with ctx().db.session() as s:
        f = s.get(SavedFilter, fid)
        if not f:
            raise NotFound("Saved filter not found.")
        s.delete(f)
    return jsonify(ok=True)


# ---- background jobs: enrich / audit / analyze ------------------------------
def _start_job(kind: str, business_ids: list, psi: bool = False) -> int:
    c = ctx()
    if c.jobs.has_active(kind):
        raise Conflict(f"A {kind} batch is already running.")
    payload = {"business_ids": business_ids, "psi": psi}
    fn = {"audit": lambda jc, p: audits_svc.run_audit_job(c.db, c.config, jc, p),
          "enrich": lambda jc, p: enrichment_svc.run_enrich_job(c.db, c.config, jc, p),
          "analyze": lambda jc, p: workflow_svc.run_analyze_job(c.db, c.config, jc, p)}[kind]
    return c.jobs.submit(kind, payload, fn, total=len(business_ids))


@bp.get("/audits")
def audits_list():
    page = get_int(request.args, "page", default=1, min_value=1)
    per = get_int(request.args, "per_page", default=25, min_value=1, max_value=100)
    cls = get_str(request.args, "classification")
    with ctx().db.session() as s:
        q = select(WebsiteAudit)
        cq = select(func.count(WebsiteAudit.id))
        if cls:
            get_choice({"c": cls}, "c", list(audits_svc.CLASSIFICATION_LABELS), required=True)
            q, cq = q.where(WebsiteAudit.classification == cls), cq.where(WebsiteAudit.classification == cls)
        total = s.scalar(cq)
        rows = s.scalars(q.options(joinedload(WebsiteAudit.business).joinedload(Business.lead)).order_by(WebsiteAudit.id.desc())
                         .limit(per).offset((page - 1) * per)).unique()
        items = [leads_svc.serialize_audit(a, with_business=True) for a in rows]
        pending = s.scalar(select(func.count(Business.id)).where(Business.web_presence == "not_audited", Business.website_status == "has_website"))
        presence = dict(s.execute(select(Business.web_presence, func.count()).group_by(Business.web_presence)).all())
        return jsonify(items=items, total=total, page=page, per_page=per, unaudited=pending, presence=presence,
                       labels=audits_svc.CLASSIFICATION_LABELS)


@bp.post("/audits/run")
def audits_run():
    d = body()
    scope = get_choice(d, "scope", ["unaudited", "ids"], required=True)
    with ctx().db.session() as s:
        if scope == "ids":
            ids = get_int_list(d, "lead_ids", max_items=500)
            bids = [b for (b,) in s.execute(select(Business.id).join(Lead, Lead.business_id == Business.id)
                                            .where(Lead.id.in_(ids), Business.website_status == "has_website"))]
        else:
            limit = get_int(d, "limit", default=50, min_value=1, max_value=500)
            bids = [b for (b,) in s.execute(select(Business.id).where(Business.website_status == "has_website", Business.web_presence == "not_audited")
                                            .order_by(Business.id).limit(limit))]
    if not bids:
        raise ValidationError("Nothing to audit: no matching businesses with a website of their own.")
    return jsonify(job_id=_start_job("audit", bids, get_bool(d, "psi")), count=len(bids)), 202


@bp.post("/enrich/run")
def enrich_run():
    d = body()
    scope = get_choice(d, "scope", ["unenriched", "ids"], required=True)
    with ctx().db.session() as s:
        if scope == "ids":
            bids = _business_ids(s, get_int_list(d, "lead_ids", max_items=500))
        else:
            bids = [b for (b,) in s.execute(select(Business.id).where(Business.enriched_at.is_(None)).order_by(Business.id)
                                            .limit(get_int(d, "limit", default=50, min_value=1, max_value=500)))]
    if not bids:
        raise ValidationError("Nothing to enrich.")
    return jsonify(job_id=_start_job("enrich", bids), count=len(bids)), 202


# ---- campaigns --------------------------------------------------------------
@bp.get("/campaigns")
def campaigns_list():
    with ctx().db.session() as s:
        return jsonify(items=campaigns_svc.list_campaigns(s))


@bp.post("/campaigns")
def campaigns_create():
    d = body()
    with ctx().db.session() as s:
        return jsonify(campaigns_svc.serialize(s, campaigns_svc.create(s, d))), 201


@bp.get("/campaigns/<int:cid>")
def campaigns_get(cid):
    with ctx().db.session() as s:
        c = campaigns_svc.get(s, cid)
        return jsonify(campaign=campaigns_svc.serialize(s, c), members=campaigns_svc.members(s, cid, request.args.get("state")))


@bp.patch("/campaigns/<int:cid>")
def campaigns_update(cid):
    d = body()
    with ctx().db.session() as s:
        c = campaigns_svc.update(s, campaigns_svc.get(s, cid), d)
        s.flush()
        return jsonify(campaigns_svc.serialize(s, c))


@bp.delete("/campaigns/<int:cid>")
def campaigns_delete(cid):
    with ctx().db.session() as s:
        s.delete(campaigns_svc.get(s, cid))
    return jsonify(ok=True)


@bp.post("/campaigns/<int:cid>/leads")
def campaigns_add_leads(cid):
    ids = get_int_list(body(), "lead_ids")
    with ctx().db.session() as s:
        return jsonify(added=campaigns_svc.add_leads(s, cid, ids))


@bp.delete("/campaigns/<int:cid>/leads/<int:lead_id>")
def campaigns_remove_lead(cid, lead_id):
    with ctx().db.session() as s:
        return jsonify(removed=campaigns_svc.remove_leads(s, cid, [lead_id]))


@bp.post("/campaigns/<int:cid>/leads/<int:lead_id>/convert")
def campaigns_convert(cid, lead_id):
    d = request.get_json(silent=True) or {}
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, lead_id)
        campaigns_svc.mark_converted(s, cid, lead, set_won=get_bool(d, "set_won"))
        s.flush()
        return jsonify(campaigns_svc.serialize(s, campaigns_svc.get(s, cid)))


@bp.patch("/campaigns/<int:cid>/leads/<int:lead_id>")
def campaigns_member_state(cid, lead_id):
    d = body()
    with ctx().db.session() as s:
        campaigns_svc.set_member_state(s, cid, leads_svc.get_lead(s, lead_id), d.get("state"))
        s.flush()
        return jsonify(campaigns_svc.serialize(s, campaigns_svc.get(s, cid)))


# ---- tasks ------------------------------------------------------------------
@bp.get("/tasks")
def tasks_list():
    a = request.args
    view = get_choice(a, "view", tasks_svc.VIEWS, default="open")
    with ctx().db.session() as s:
        return jsonify(items=tasks_svc.list_tasks(s, view, lead_id=get_int(a, "lead_id", min_value=1),
                                                  campaign_id=get_int(a, "campaign_id", min_value=1), priority=a.get("priority") or None),
                       counts=tasks_svc.counts(s))


@bp.post("/tasks")
def tasks_create():
    d = body()
    with ctx().db.session() as s:
        lead = leads_svc.get_lead(s, get_int(d, "lead_id", required=True, min_value=1))
        t = leads_svc.create_task(s, lead, d)
        s.flush()
        return jsonify(leads_svc.serialize_task(t, with_lead=True)), 201


@bp.patch("/tasks/<int:task_id>")
def tasks_update(task_id):
    d = body()
    with ctx().db.session() as s:
        t = tasks_svc.update_task(s, tasks_svc.get_task(s, task_id), d)
        s.flush()
        return jsonify(leads_svc.serialize_task(t, with_lead=True))


@bp.delete("/tasks/<int:task_id>")
def tasks_delete(task_id):
    with ctx().db.session() as s:
        s.delete(tasks_svc.get_task(s, task_id))
    return jsonify(ok=True)


# ---- pipeline stages --------------------------------------------------------
@bp.get("/stages")
def stages_list():
    with ctx().db.session() as s:
        return jsonify(items=pipeline_svc.list_stages(s, with_counts=True))


@bp.post("/stages")
def stages_create():
    d = body()
    with ctx().db.session() as s:
        return jsonify(pipeline_svc.serialize(pipeline_svc.create(s, d))), 201


@bp.patch("/stages/<int:stage_id>")
def stages_update(stage_id):
    d = body()
    with ctx().db.session() as s:
        return jsonify(pipeline_svc.serialize(pipeline_svc.update(s, stage_id, d)))


@bp.put("/stages/order")
def stages_reorder():
    ids = get_int_list(body(), "ids")
    with ctx().db.session() as s:
        return jsonify(items=pipeline_svc.reorder(s, ids))


@bp.delete("/stages/<int:stage_id>")
def stages_delete(stage_id):
    with ctx().db.session() as s:
        moved = pipeline_svc.delete(s, stage_id, request.args.get("move_to"))
    return jsonify(ok=True, moved=moved)


# ---- settings / scoring / quotas / maintenance ------------------------------
@bp.get("/settings")
def settings_get():
    c = ctx()
    with c.db.session() as s:
        return jsonify(settings=settings_svc.get_all(s), providers=c.providers.describe(), quotas=quota_svc.limits(s, c.config),
                       database=c.db.engine.url.render_as_string(hide_password=True), dialect=c.db.engine.dialect.name,
                       version=__version__, pagespeed_key_configured=bool(c.config.pagespeed_api_key))


@bp.put("/settings")
def settings_put():
    d = body()
    with ctx().db.session() as s:
        return jsonify(settings=settings_svc.update(s, d))


@bp.get("/scoring")
def scoring_get():
    with ctx().db.session() as s:
        return jsonify(config=scoring_svc.get_config(s), defaults=scoring_svc.DEFAULT_CONFIG,
                       factors={k: {"label": v["label"], "help": v["help"]} for k, v in scoring_svc.FACTORS.items()},
                       disclaimer=scoring_svc.DISCLAIMER)


@bp.put("/scoring")
def scoring_put():
    d = body()
    with ctx().db.session() as s:
        cfg = scoring_svc.save_config(s, d, reset=get_bool(d, "reset"))
        n = scoring_svc.rescore_all(s)
        return jsonify(config=cfg, rescored=n)


@bp.put("/quotas")
def quotas_put():
    c = ctx()
    d = body()
    with c.db.session() as s:
        return jsonify(quotas=quota_svc.update(s, c.config, d))


@bp.post("/maintenance/rescore")
def maintenance_rescore():
    with ctx().db.session() as s:
        n = scoring_svc.rescore_all(s)
    return jsonify(rescored=n)
