"""API quota management: a usage ledger plus per-provider monthly limits stored in settings."""
from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Config
from ..errors import ValidationError
from ..models import ApiUsage, AppSetting
from ..util import utcnow

KEY = "quotas"
KNOWN = ("google_places", "osm", "pagespeed")


def month_start():
    return utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def record(session: Session, provider: str, requests: int = 1) -> None:
    if requests > 0:
        session.add(ApiUsage(provider=provider, requests=requests))


def used_this_month(session: Session, provider: str) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(ApiUsage.requests), 0)).where(
        ApiUsage.provider == provider, ApiUsage.created_at >= month_start())) or 0)


def _stored(session: Session) -> dict:
    row = session.get(AppSetting, KEY)
    try:
        return json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}


def limits(session: Session, config: Config) -> dict:
    """{provider: {monthly_limit, enforce, used, remaining}}; monthly_limit 0 = unlimited."""
    stored = _stored(session)
    out = {}
    for p in KNOWN:
        default_limit = config.monthly_free_requests if p == "google_places" else 0
        cfg = stored.get(p, {})
        limit = int(cfg.get("monthly_limit", default_limit))
        used = used_this_month(session, p)
        out[p] = {"monthly_limit": limit, "enforce": bool(cfg.get("enforce", False)), "used": used,
                  "remaining": max(limit - used, 0) if limit else None}
    return out


def remaining_for_run(session: Session, config: Config, provider: str):
    """Requests this run may still spend, or None if not enforced / unlimited."""
    q = limits(session, config).get(provider)
    if not q or not q["enforce"] or not q["monthly_limit"]:
        return None
    return q["remaining"]


def update(session: Session, config: Config, data: dict) -> dict:
    stored = _stored(session)
    for p, vals in (data or {}).items():
        if p not in KNOWN or not isinstance(vals, dict):
            raise ValidationError(f"Unknown provider '{p}'.")
        try:
            limit = int(vals.get("monthly_limit", 0))
        except (TypeError, ValueError):
            raise ValidationError("monthly_limit must be a whole number.") from None
        if not 0 <= limit <= 10_000_000:
            raise ValidationError("monthly_limit must be between 0 and 10,000,000 (0 = unlimited).")
        stored[p] = {"monthly_limit": limit, "enforce": bool(vals.get("enforce", False))}
    row = session.get(AppSetting, KEY)
    if row:
        row.value = json.dumps(stored)
    else:
        session.add(AppSetting(key=KEY, value=json.dumps(stored)))
    session.flush()
    return limits(session, config)
