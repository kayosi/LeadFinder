"""Small, dependency-free input validators. All raise ValidationError."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Optional

from .errors import ValidationError


def require_json(data: Any) -> dict:
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object.")
    return data


def get_str(d: dict, key: str, *, required=False, max_len=255, default="") -> str:
    v = d.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ValidationError(f"'{key}' is required.", details={key: "required"})
        return default
    if not isinstance(v, str):
        raise ValidationError(f"'{key}' must be a string.", details={key: "must be a string"})
    v = v.strip()
    if len(v) > max_len:
        raise ValidationError(f"'{key}' is too long (max {max_len}).", details={key: "too long"})
    return v


def get_int(d: dict, key: str, *, required=False, default: Optional[int] = None,
            min_value: Optional[int] = None, max_value: Optional[int] = None) -> Optional[int]:
    v = d.get(key)
    if v is None or v == "":
        if required:
            raise ValidationError(f"'{key}' is required.", details={key: "required"})
        return default
    if isinstance(v, bool):
        raise ValidationError(f"'{key}' must be an integer.", details={key: "must be an integer"})
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValidationError(f"'{key}' must be an integer.", details={key: "must be an integer"}) from None
    if min_value is not None and n < min_value:
        raise ValidationError(f"'{key}' must be at least {min_value}.", details={key: f">= {min_value}"})
    if max_value is not None and n > max_value:
        raise ValidationError(f"'{key}' must be at most {max_value}.", details={key: f"<= {max_value}"})
    return n


def get_float(d: dict, key: str, *, min_value: float, max_value: float) -> Optional[float]:
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValidationError(f"'{key}' must be a number.", details={key: "must be a number"}) from None
    if not (min_value <= f <= max_value):
        raise ValidationError(f"'{key}' must be between {min_value} and {max_value}.")
    return f


def get_choice(d: dict, key: str, choices: Iterable[str], *, default: Optional[str] = None,
               required=False) -> Optional[str]:
    v = d.get(key)
    if v is None or v == "":
        if required:
            raise ValidationError(f"'{key}' is required.", details={key: "required"})
        return default
    choices = list(choices)
    if v not in choices:
        raise ValidationError(f"'{key}' must be one of: {', '.join(choices)}.", details={key: "invalid choice"})
    return v


def get_bool(d: dict, key: str, default=False) -> bool:
    v = d.get(key, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.lower() in ("1", "true", "yes", "on")
    return bool(v)


def get_datetime(d: dict, key: str, *, required=False) -> Optional[datetime]:
    v = d.get(key)
    if v in (None, ""):
        if required:
            raise ValidationError(f"'{key}' is required.", details={key: "required"})
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"'{key}' must be an ISO date/time.", details={key: "invalid date"}) from None
    if dt.tzinfo is not None:
        from datetime import timezone
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def get_int_list(d: dict, key: str, *, max_items=5000) -> list:
    v = d.get(key)
    if not isinstance(v, list) or not v:
        raise ValidationError(f"'{key}' must be a non-empty list.", details={key: "required"})
    if len(v) > max_items:
        raise ValidationError(f"'{key}' has too many items (max {max_items}).")
    try:
        return [int(x) for x in v]
    except (TypeError, ValueError):
        raise ValidationError(f"'{key}' must contain integers.") from None


def escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
