"""Structured logging with secret redaction."""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone

_GOOGLE_KEY = re.compile(r"AIza[0-9A-Za-z_\-]{30,}")
_KEY_PARAM = re.compile(r"(key=|X-Goog-Api-Key['\":\s]+)[^&\s'\"]+", re.IGNORECASE)


class RedactFilter(logging.Filter):
    def __init__(self, secrets_to_hide=()):
        super().__init__()
        self.secrets = [s for s in secrets_to_hide if s]

    def redact(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "[REDACTED]")
        text = _GOOGLE_KEY.sub("[REDACTED]", text)
        return _KEY_PARAM.sub(r"\1[REDACTED]", text)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redact(record.getMessage())
        record.args = ()
        return True


def redact_text(text: str) -> str:
    """Remove API keys from text that will be stored or shown to users (job errors, etc.)."""
    text = _GOOGLE_KEY.sub("[REDACTED]", str(text))
    return _KEY_PARAM.sub(r"\1[REDACTED]", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for k, v in getattr(record, "extra_fields", {}).items():
            payload[k] = v
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO", fmt: str = "text", secrets_to_hide=()) -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_leadfinder", False):
            root.removeHandler(h)
    handler = logging.StreamHandler(sys.stderr)
    handler._leadfinder = True  # type: ignore[attr-defined]
    handler.addFilter(RedactFilter(secrets_to_hide))
    handler.setFormatter(JsonFormatter() if fmt == "json"
                         else logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(getattr(logging, level, logging.INFO))
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("alembic").setLevel(logging.WARNING)
