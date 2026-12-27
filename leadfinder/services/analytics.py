from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Config
from ..models import (Activity, Business, CampaignMember, FollowUpTask, Lead, PipelineStage, SearchHistory, WebsiteAudit)
from ..util import utcnow
from . import pipeline, quota
from .audits import CLASSIFICATION_LABELS


def _group(session: Session, col, *where, limit=10, label_none="Unknown"):
    q = select(col, func.count()).select_from(Lead).join(Business, Lead.business_id == Business.id)
    for w in where:
        q = q.where(w)
    rows = session.execute(q.group_by(col).order_by(func.count().desc()).limit(limit)).all()
    return [{"label": r[0] or label_none, "count": r[1]} for r in rows]


def funnel(session: Session) -> list:
    """The intended workflow as counts: how many leads have reached each step."""
    total = session.scalar(select(func.count(Lead.id))) or 0
    first = pipeline.default_key(session)
    enriched = session.scalar(select(func.count(Business.id)).where(Business.enriched_at.is_not(None))) or 0
    audited = session.scalar(select(func.count(func.distinct(WebsiteAudit.business_id)))) or 0
    qualified = session.scalar(select(func.count(Lead.id)).where(Lead.status != first)) or 0
    in_campaign = session.scalar(select(func.count(func.distinct(CampaignMember.lead_id)))) or 0
    contacted = session.scalar(select(func.count(Lead.id)).where(Lead.last_contacted_at.is_not(None))) or 0
    scheduled = session.scalar(select(func.count(func.distinct(FollowUpTask.lead_id)))) or 0
    won = session.scalar(select(func.count(Lead.id)).join(PipelineStage, PipelineStage.key == Lead.status).where(PipelineStage.kind == "won")) or 0
    return [{"label": l, "count": c} for l, c in (("Discovered", total), ("Enriched", enriched), ("Website audited", audited),
            ("Moved past first stage", qualified), ("In a campaign", in_campaign), ("Contacted", contacted),
            ("Follow-up scheduled", scheduled), ("Won", won))]


def overview(session: Session) -> dict:
    now = utcnow()
    total = session.scalar(select(func.count(Lead.id))) or 0
    stages = pipeline.list_stages(session, with_counts=True)
    by_site = {s: n for s, n in session.execute(select(Business.website_status, func.count()).group_by(Business.website_status))}
    open_tasks = session.scalar(select(func.count(FollowUpTask.id)).where(FollowUpTask.completed_at.is_(None))) or 0
    overdue = session.scalar(select(func.count(FollowUpTask.id)).where(FollowUpTask.completed_at.is_(None), FollowUpTask.due_at < now)) or 0
    new_week = session.scalar(select(func.count(Lead.id)).where(Lead.created_at >= now - timedelta(days=7))) or 0
    won = sum(s["lead_count"] for s in stages if s["kind"] == "won")
    contacted = session.scalar(select(func.count(Lead.id)).where(Lead.last_contacted_at.is_not(None))) or 0
    return {"total_leads": total, "new_this_week": new_week, "stages": stages, "by_website_status": by_site,
            "open_tasks": open_tasks, "overdue_tasks": overdue, "won": won, "contacted": contacted,
            "conversion_rate": round(100 * won / contacted, 1) if contacted else 0.0,
            "hot_leads": session.scalar(select(func.count(Lead.id)).where(Lead.score >= 65)) or 0,
            "unaudited_sites": session.scalar(select(func.count(Business.id)).where(Business.web_presence == "not_audited")) or 0,
            "funnel": funnel(session)}


def parse_range(args) -> tuple:
    """Return (start, end_exclusive, meta). Dates are YYYY-MM-DD, inclusive; both optional (= all time)."""
    from datetime import datetime
    from ..errors import ValidationError

    def one(key):
        v = (args.get(key) or "").strip()
        if not v:
            return None
        try:
            return datetime.strptime(v, "%Y-%m-%d")
        except ValueError:
            raise ValidationError(f"'{key}' must be a date in YYYY-MM-DD format.", details={key: "invalid date"}) from None
    start, end = one("from"), one("to")
    if start and end and start > end:
        raise ValidationError("'from' must not be after 'to'.", details={"from": "after to"})
    if start and end and (end - start).days > 366 * 5:
        raise ValidationError("Choose a range of 5 years or less.")
    end_x = end + timedelta(days=1) if end else None
    return start, end_x, {"from": start.date().isoformat() if start else None, "to": end.date().isoformat() if end else None}


def _in(col, start, end_x):
    out = []
    if start is not None:
        out.append(col >= start)
    if end_x is not None:
        out.append(col < end_x)
    return out


def analytics(session: Session, config: Config, start=None, end_x=None, range_meta=None) -> dict:
    """Dashboard data. Every number is computed from stored rows; ``start``/``end_x`` restrict the lead cohort
    (leads saved in the range), discovery (businesses first seen), follow-ups (due in range) and activity."""
    from sqlalchemy import case
    now = utcnow()
    cohort = _in(Lead.created_at, start, end_x)

    def count_leads(*extra):
        return session.scalar(select(func.count(Lead.id)).where(*cohort, *extra)) or 0

    stages = pipeline.list_stages(session)              # ordered
    kind_of = {st["key"]: st["kind"] for st in stages}
    per_stage = dict(session.execute(select(Lead.status, func.count()).where(*cohort).group_by(Lead.status)).all())
    saved = sum(per_stage.values())
    won = sum(n for k, n in per_stage.items() if kind_of.get(k) == "won")
    lost = sum(n for k, n in per_stage.items() if kind_of.get(k) == "lost")
    # "reached" = currently in this stage or any later open/won stage (lost leads are counted only in Lost)
    order = [st["key"] for st in stages if st["kind"] != "lost"]
    reached = {k: sum(per_stage.get(j, 0) for j in order[i:]) for i, k in enumerate(order)}
    contacted_any = count_leads(Lead.last_contacted_at.is_not(None))
    discovered = session.scalar(select(func.count(Business.id)).where(*_in(Business.first_seen_at, start, end_x))) or 0

    totals = {
        "businesses_discovered": discovered, "saved_leads": saved,
        "qualified": per_stage.get("qualified", 0), "contacted": per_stage.get("contacted", 0),
        "interested": per_stage.get("interested", 0), "won": won, "lost": lost,
        "ever_contacted": contacted_any,
        "conversion_rate": round(100 * won / saved, 1) if saved else None,          # won / saved leads
        "win_rate": round(100 * won / (won + lost), 1) if (won + lost) else None,   # won / decided
        "contact_rate": round(100 * contacted_any / saved, 1) if saved else None,
    }
    stage_rows = [{"key": st["key"], "label": st["name"], "kind": st["kind"], "count": per_stage.get(st["key"], 0),
                   "reached": reached.get(st["key"])} for st in stages]

    # ---- distributions (restricted to the cohort) ----
    def group(expr, limit=10, none="Unknown"):
        q = (select(expr, func.count()).select_from(Lead).join(Business, Lead.business_id == Business.id)
             .where(*cohort).group_by(expr).order_by(func.count().desc()).limit(limit))
        return [{"label": r[0] or none, "count": r[1]} for r in session.execute(q).all()]

    industry = group(func.coalesce(Business.industry, Lead.niche))
    loc_expr = func.coalesce(Business.city, "") + case((Business.country.is_not(None), ", " + func.coalesce(Business.country, "")), else_="")
    location = [{"label": r["label"].strip(", ") or "Unknown", "count": r["count"]} for r in group(loc_expr)]
    web_presence = [{"label": CLASSIFICATION_LABELS.get(r["label"], r["label"]), "count": r["count"]} for r in group(Business.web_presence)]
    buckets = [("0-19", 0, 19), ("20-39", 20, 39), ("40-59", 40, 59), ("60-79", 60, 79), ("80-100", 80, 100)]
    score_dist = [{"label": lbl, "count": count_leads(Lead.score >= lo, Lead.score <= hi)} for lbl, lo, hi in buckets]
    unscored = count_leads(Lead.score.is_(None))
    cats: dict = {}
    conf: dict = {}
    for (bd,) in session.execute(select(Lead.score_breakdown).where(*cohort)):
        if bd:
            lab = bd.get("category_label", "Unknown")
            cats[lab] = cats.get(lab, 0) + 1
            lv = (bd.get("confidence") or {}).get("level", "unknown")
            conf[lv] = conf.get(lv, 0) + 1
    avg = session.scalar(select(func.avg(Lead.score)).where(*cohort))

    # ---- campaigns (totals are not date-filtered: membership has no single date) ----
    from . import campaigns as campaigns_svc
    camp = [{"id": c["id"], "name": c["name"], "status": c["status"], "leads": c["lead_count"], "contacted": c["contacted"],
             "responded": c["responded"], "converted": c["converted"], "attempts": c["attempts"],
             "response_rate": c["response_rate"], "conversion_rate": c["conversion_rate"]} for c in campaigns_svc.list_campaigns(session)]

    # ---- follow-ups due in range ----
    due_in = _in(FollowUpTask.due_at, start, end_x)
    total_due = session.scalar(select(func.count(FollowUpTask.id)).where(*due_in)) or 0
    completed = session.scalar(select(func.count(FollowUpTask.id)).where(*due_in, FollowUpTask.completed_at.is_not(None))) or 0
    on_time = session.scalar(select(func.count(FollowUpTask.id)).where(*due_in, FollowUpTask.completed_at.is_not(None),
                                                                       FollowUpTask.completed_at <= FollowUpTask.due_at)) or 0
    overdue_open = session.scalar(select(func.count(FollowUpTask.id)).where(*due_in, FollowUpTask.completed_at.is_(None), FollowUpTask.due_at < now)) or 0
    followups = {"due": total_due, "completed": completed, "completed_on_time": on_time, "overdue_open": overdue_open,
                 "open": total_due - completed,
                 "completion_rate": round(100 * completed / total_due, 1) if total_due else None,
                 "on_time_rate": round(100 * on_time / completed, 1) if completed else None}

    # ---- recent activity and timelines ----
    act_in = _in(Activity.created_at, start, end_x)
    recent = session.execute(select(Activity, Lead.id, Business.name).join(Lead, Activity.lead_id == Lead.id).join(Business, Lead.business_id == Business.id)
                             .where(*act_in, Activity.type != "system").order_by(Activity.created_at.desc(), Activity.id.desc()).limit(15)).all()
    recent_activity = [{"id": a.id, "lead_id": lid, "lead_name": name, "type": a.type, "outcome": a.outcome,
                        "body": (a.body or "")[:160], "created_at": a.created_at.isoformat() + "Z"} for a, lid, name in recent]
    day = func.date(Lead.created_at)
    created = session.execute(select(day, func.count()).where(*cohort).group_by(day).order_by(day)).all()
    searches_day = func.date(SearchHistory.created_at)
    sh = session.execute(select(searches_day, func.sum(SearchHistory.requests_used), func.sum(SearchHistory.new_businesses))
                         .where(SearchHistory.created_at >= now - timedelta(days=30)).group_by(searches_day).order_by(searches_day)).all()
    camp_rows = session.execute(select(CampaignMember.state, func.count()).group_by(CampaignMember.state)).all()
    return {
        "range": range_meta or {"from": None, "to": None}, "generated_at": now.isoformat() + "Z",
        "totals": totals, "stages": stage_rows, "followups": followups, "campaigns": camp, "recent_activity": recent_activity,
        "by_industry": industry, "by_location": location, "by_web_presence": web_presence,
        "score_distribution": score_dist, "unscored": unscored, "average_score": round(avg, 1) if avg is not None else None,
        "by_opportunity": [{"label": k, "count": v} for k, v in sorted(cats.items(), key=lambda x: -x[1])],
        "by_confidence": [{"label": k, "count": v} for k, v in sorted(conf.items(), key=lambda x: -x[1])],
        "leads_per_day": [{"label": str(d), "count": n} for d, n in created],
        "requests_per_day": [{"label": str(d), "requests": int(r or 0), "new": int(n or 0)} for d, r, n in sh],
        "campaign_outreach": [{"label": k.replace("_", " "), "count": v} for k, v in camp_rows],
        "quotas": quota.limits(session, config),
        # kept for API compatibility with the previous release
        "by_status": [{"label": r["label"], "count": r["count"]} for r in stage_rows],
        "by_website_status": _group(session, Business.website_status),
        "by_niche": industry, "by_city": _group(session, Business.city), "by_country": _group(session, Business.country),
        "by_priority": _group(session, Lead.priority), "funnel": funnel(session),
    }
