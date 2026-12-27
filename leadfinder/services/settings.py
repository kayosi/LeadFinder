"""Key/value application settings stored in the database (never secrets)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..errors import ValidationError
from ..models import AppSetting
from ..services.catalog import COUNTRIES
from ..validation import get_choice, get_int, get_str

DEFAULTS = {"default_country": "", "default_website_filter": "any", "default_max_requests": "100",
            "default_radius_m": "", "default_per_page": "25"}


def get_all(session: Session) -> dict:
    vals = dict(DEFAULTS)
    for row in session.query(AppSetting).all():
        if row.key in DEFAULTS:
            vals[row.key] = row.value or ""
    return vals


def update(session: Session, data: dict) -> dict:
    clean: dict = {}
    if "default_country" in data:
        c = get_str(data, "default_country", max_len=80)
        clean["default_country"] = c
    if "default_website_filter" in data:
        clean["default_website_filter"] = get_choice(
            data, "default_website_filter", ["any", "no_website", "social_only", "has_website", "missing"], required=True)
    if "default_max_requests" in data:
        clean["default_max_requests"] = str(get_int(data, "default_max_requests", required=True, min_value=1, max_value=5000))
    if "default_radius_m" in data:
        r = get_int(data, "default_radius_m", min_value=100, max_value=50000)
        clean["default_radius_m"] = "" if r is None else str(r)
    if "default_per_page" in data:
        clean["default_per_page"] = str(get_int(data, "default_per_page", required=True, min_value=10, max_value=100))
    if not clean:
        raise ValidationError("No recognised settings supplied.")
    for k, v in clean.items():
        row = session.get(AppSetting, k)
        if row:
            row.value = v
        else:
            session.add(AppSetting(key=k, value=v))
    session.flush()
    return get_all(session)
