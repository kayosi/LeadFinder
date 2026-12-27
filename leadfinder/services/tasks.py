"""Follow-up tasks. A task is only ever completed by an explicit user action; completion is logged."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..errors import NotFound, ValidationError
from ..models import Activity, FollowUpTask, Lead, PRIORITIES
from ..util import utcnow
from ..validation import get_bool, get_choice, get_datetime, get_int, get_str
from .leads import serialize_task

PRIORITY_RANK = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
VIEWS = ["open", "overdue", "today", "upcoming", "reminders", "completed"]


def list_tasks(session: Session, view: str = "open", *, lead_id=None, campaign_id=None, priority=None) -> list:
    q = select(FollowUpTask).options(joinedload(FollowUpTask.lead).joinedload(Lead.business), joinedload(FollowUpTask.campaign))
    now = utcnow()
    open_ = FollowUpTask.completed_at.is_(None)
    if view == "overdue":
        q = q.where(open_, FollowUpTask.due_at < now)
    elif view == "today":
        q = q.where(open_, FollowUpTask.due_at <= now.replace(hour=23, minute=59, second=59))
    elif view == "upcoming":
        q = q.where(open_, FollowUpTask.due_at >= now)
    elif view == "reminders":
        q = q.where(open_, FollowUpTask.remind_at.is_not(None), FollowUpTask.remind_at <= now, FollowUpTask.reminder_dismissed_at.is_(None))
    elif view == "completed":
        q = q.where(FollowUpTask.completed_at.is_not(None))
    else:
        q = q.where(open_)
    if lead_id:
        q = q.where(FollowUpTask.lead_id == lead_id)
    if campaign_id:
        q = q.where(FollowUpTask.campaign_id == campaign_id)
    if priority:
        q = q.where(FollowUpTask.priority == get_choice({"p": priority}, "p", PRIORITIES, required=True))
    q = q.order_by(FollowUpTask.completed_at.desc() if view == "completed" else FollowUpTask.due_at).limit(500)
    items = [serialize_task(t, with_lead=True) for t in session.scalars(q).unique()]
    if view != "completed":
        items.sort(key=lambda t: (t["due_at"], PRIORITY_RANK[t["priority"]]))
    return items


def counts(session: Session) -> dict:
    return {v: len(list_tasks(session, v)) for v in ("open", "overdue", "today", "reminders")}


def get_task(session: Session, task_id: int) -> FollowUpTask:
    t = session.get(FollowUpTask, task_id)
    if not t:
        raise NotFound("Task not found.")
    return t


def update_task(session: Session, t: FollowUpTask, data: dict) -> FollowUpTask:
    if "title" in data:
        t.title = get_str(data, "title", required=True)
    if "notes" in data:
        t.notes = get_str(data, "notes", max_len=2000) or None
    if "priority" in data:
        t.priority = get_choice(data, "priority", PRIORITIES, required=True)
    if "due_at" in data:
        t.due_at = get_datetime(data, "due_at", required=True)
        t.reminder_dismissed_at = None
    if "remind_at" in data:
        t.remind_at = get_datetime(data, "remind_at")
        t.reminder_dismissed_at = None
    if t.remind_at and t.remind_at > t.due_at:
        raise ValidationError("The reminder must be before the due date.", details={"remind_at": "after due date"})
    if "campaign_id" in data:
        t.campaign_id = get_int(data, "campaign_id", min_value=1)
    if "completed" in data:
        # Only an explicit boolean from the user changes completion. Anything else is rejected, never coerced.
        if not isinstance(data["completed"], bool):
            raise ValidationError("'completed' must be true or false.")
        if data["completed"] and t.completed_at is None:
            t.completed_at = utcnow()
            t.completion_note = get_str(data, "completion_note", max_len=2000) or None
            session.add(Activity(lead_id=t.lead_id, type="system", campaign_id=t.campaign_id,
                                 body=f"Follow-up completed: {t.title}" + (f" — {t.completion_note}" if t.completion_note else "")))
        elif not data["completed"] and t.completed_at is not None:
            t.completed_at, t.completion_note = None, None
            session.add(Activity(lead_id=t.lead_id, type="system", campaign_id=t.campaign_id, body=f"Follow-up reopened: {t.title}"))
    if get_bool(data, "dismiss_reminder", False):
        t.reminder_dismissed_at = utcnow()
    snooze = get_int(data, "snooze_hours", min_value=1, max_value=24 * 30)
    if snooze:
        t.remind_at = utcnow() + timedelta(hours=snooze)
        t.reminder_dismissed_at = None
        if t.remind_at > t.due_at:
            t.due_at = t.remind_at
    return t
