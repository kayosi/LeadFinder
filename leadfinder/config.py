"""Centralised configuration, read once from the environment (and an optional .env file)."""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger(__name__)


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # python-dotenv is optional at runtime
        return
    load_dotenv(PROJECT_ROOT / ".env", override=False)


def _bool(value: Optional[str], default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _opt_bool(value: Optional[str]) -> Optional[bool]:
    return None if value is None or value.strip() == "" else _bool(value, False)


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def _int(name: str, default: int) -> int:
    return int(_float(name, default))


def normalize_database_url(url: str) -> str:
    """Resolve relative SQLite paths against the project root and fix legacy postgres:// URLs."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    prefix = "sqlite:///"
    if url.startswith(prefix) and not url.startswith("sqlite:////") and url != "sqlite:///:memory:":
        rel = url[len(prefix):]
        if rel and not os.path.isabs(rel):
            return prefix + str((PROJECT_ROOT / rel).resolve())
    return url


@dataclass
class Config:
    database_url: str = ""
    secret_key: str = ""
    google_api_key: str = field(default="", repr=False)
    host: str = "127.0.0.1"
    port: int = 5000
    open_browser: bool = True
    auto_migrate: bool = True
    allowed_hosts: tuple = ()
    log_level: str = "INFO"
    log_format: str = "text"
    google_min_interval: float = 0.2
    google_page_delay: float = 2.0
    google_timeout: float = 30.0
    google_max_retries: int = 4
    monthly_free_requests: int = 1000
    audit_timeout: float = 10.0
    audit_max_bytes: int = 1_000_000
    audit_max_links: int = 15
    pagespeed_api_key: str = field(default="", repr=False)
    pagespeed_timeout: float = 90.0
    osm_contact_email: str = ""
    osm_nominatim_url: str = "https://nominatim.openstreetmap.org"
    osm_overpass_url: str = "https://overpass-api.de/api/interpreter"
    enrich_collect_emails: bool = True
    enrich_timeout: float = 10.0
    jobs_sync: bool = False
    testing: bool = False
    secret_key_generated: bool = False
    # --- production / security ---
    app_env: str = "development"            # development | production
    auth_required: Optional[bool] = None    # None = automatic (required in production or when bound to a non-loopback host)
    secure_cookies: Optional[bool] = None   # None = automatic (on in production)
    session_hours: int = 12
    admin_email: str = ""
    admin_password: str = field(default="", repr=False)
    trust_proxy: int = 0                    # number of reverse proxies in front (X-Forwarded-*)
    login_max_attempts: int = 5
    login_window_minutes: int = 15
    rate_limit_per_minute: int = 600        # per client, whole /api
    heavy_rate_limit_per_minute: int = 20   # search / audit / enrich / import / export
    import_max_rows: int = 5000
    import_max_bytes: int = 5_000_000
    job_workers: int = 2
    job_timeout_minutes: int = 60

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_loopback(self) -> bool:
        return self.host in ("127.0.0.1", "localhost", "::1")

    @property
    def requires_auth(self) -> bool:
        if self.auth_required is not None:
            return self.auth_required
        return self.is_production or not self.is_loopback

    @property
    def cookies_secure(self) -> bool:
        return self.secure_cookies if self.secure_cookies is not None else self.is_production

    def production_problems(self) -> list:
        """Settings that must be fixed before running with APP_ENV=production."""
        out = []
        if len(self.secret_key) < 32 or self.secret_key_generated:
            out.append("SECRET_KEY must be set to a random value of at least 32 characters (e.g. `python -c \"import secrets;print(secrets.token_hex(32))\"`).")
        if not self.requires_auth:
            out.append("AUTH_REQUIRED must not be disabled in production.")
        if not self.cookies_secure:
            out.append("SECURE_COOKIES must not be disabled in production (serve over HTTPS).")
        if self.is_sqlite:
            out.append("DATABASE_URL points to SQLite. Use PostgreSQL for production (SQLite is unsuitable with multiple workers or ephemeral disks).")
        if not self.allowed_hosts:
            out.append("ALLOWED_HOSTS must list your public hostname(s).")
        return out

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv()
        secret = os.environ.get("SECRET_KEY", "")
        generated = not secret
        if generated:
            secret = secrets.token_hex(32)
            log.warning("SECRET_KEY not set; using an ephemeral key (sessions reset on restart).")
        hosts = tuple(h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip())
        return cls(
            database_url=normalize_database_url(os.environ.get("DATABASE_URL") or "sqlite:///leads.db"),
            secret_key=secret, secret_key_generated=generated,
            google_api_key=os.environ.get("GOOGLE_PLACES_API_KEY", "").strip(),
            host=os.environ.get("HOST", "127.0.0.1"),
            port=_int("PORT", 5000),
            open_browser=_bool(os.environ.get("OPEN_BROWSER"), True),
            auto_migrate=_bool(os.environ.get("AUTO_MIGRATE"), True),
            allowed_hosts=hosts,
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
            log_format=os.environ.get("LOG_FORMAT", "text").lower(),
            google_min_interval=_float("GOOGLE_MIN_INTERVAL_SECONDS", 0.2),
            google_page_delay=_float("GOOGLE_PAGE_DELAY_SECONDS", 2.0),
            google_timeout=_float("GOOGLE_TIMEOUT_SECONDS", 30.0),
            google_max_retries=_int("GOOGLE_MAX_RETRIES", 4),
            monthly_free_requests=_int("MONTHLY_FREE_REQUESTS", 1000),
            audit_timeout=_float("AUDIT_TIMEOUT_SECONDS", 10.0),
            audit_max_bytes=_int("AUDIT_MAX_BYTES", 1_000_000),
            audit_max_links=_int("AUDIT_MAX_LINKS", 15),
            pagespeed_api_key=os.environ.get("PAGESPEED_API_KEY", "").strip(),
            pagespeed_timeout=_float("PAGESPEED_TIMEOUT_SECONDS", 90.0),
            osm_contact_email=os.environ.get("OSM_CONTACT_EMAIL", "").strip(),
            osm_nominatim_url=os.environ.get("OSM_NOMINATIM_URL", "https://nominatim.openstreetmap.org"),
            osm_overpass_url=os.environ.get("OSM_OVERPASS_URL", "https://overpass-api.de/api/interpreter"),
            enrich_collect_emails=_bool(os.environ.get("ENRICH_COLLECT_EMAILS"), True),
            enrich_timeout=_float("ENRICH_TIMEOUT_SECONDS", 10.0),
            app_env=os.environ.get("APP_ENV", "development").strip().lower(),
            auth_required=_opt_bool(os.environ.get("AUTH_REQUIRED")),
            secure_cookies=_opt_bool(os.environ.get("SECURE_COOKIES")),
            session_hours=_int("SESSION_HOURS", 12),
            admin_email=os.environ.get("ADMIN_EMAIL", "").strip().lower(),
            admin_password=os.environ.get("ADMIN_PASSWORD", ""),
            trust_proxy=_int("TRUST_PROXY", 0),
            login_max_attempts=_int("LOGIN_MAX_ATTEMPTS", 5),
            login_window_minutes=_int("LOGIN_WINDOW_MINUTES", 15),
            rate_limit_per_minute=_int("RATE_LIMIT_PER_MINUTE", 600),
            heavy_rate_limit_per_minute=_int("HEAVY_RATE_LIMIT_PER_MINUTE", 20),
            import_max_rows=_int("IMPORT_MAX_ROWS", 5000),
            import_max_bytes=_int("IMPORT_MAX_BYTES", 5_000_000),
            job_workers=_int("JOB_WORKERS", 2),
            job_timeout_minutes=_int("JOB_TIMEOUT_MINUTES", 60),
        )
