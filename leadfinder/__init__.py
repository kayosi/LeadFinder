"""LeadFinder application factory."""
from __future__ import annotations

import logging
from typing import Optional

from flask import Flask

from .config import Config
from .db import Database
from .jobs import JobRunner
from .logging_config import configure_logging
from .providers import ProviderRegistry

__version__ = "3.0.0"
log = logging.getLogger(__name__)


def create_app(config: Optional[Config] = None, *, providers: Optional[ProviderRegistry] = None) -> Flask:
    config = config or Config.from_env()
    configure_logging(config.log_level, config.log_format,
                      secrets_to_hide=[config.google_api_key, config.pagespeed_api_key, config.secret_key, config.admin_password])
    if config.is_production and not config.testing:
        problems = config.production_problems()
        if problems:
            raise RuntimeError("Refusing to start with APP_ENV=production:\n  - " + "\n  - ".join(problems))
    app = Flask(__name__)
    app.config["SECRET_KEY"] = config.secret_key
    app.config["MAX_CONTENT_LENGTH"] = max(2 * 1024 * 1024, config.import_max_bytes + 65536)
    if config.trust_proxy:
        from werkzeug.middleware.proxy_fix import ProxyFix
        n = config.trust_proxy
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)
    app.config["JSON_SORT_KEYS"] = False

    if config.auto_migrate:
        from .migrate import upgrade
        upgrade(config.database_url)

    db = Database(config.database_url)
    registry = providers or ProviderRegistry(config)
    runner = JobRunner(db, sync=config.jobs_sync, workers=config.job_workers, timeout_minutes=config.job_timeout_minutes)
    app.extensions["lf"] = type("Ctx", (), {})()
    ctx = app.extensions["lf"]
    ctx.config, ctx.db, ctx.providers, ctx.jobs = config, db, registry, runner

    from .bootstrap import bootstrap
    bootstrap(db, runner, config)

    from .web import register
    register(app)
    log.info("LeadFinder %s ready (database: %s)", __version__, db.engine.url.render_as_string(hide_password=True))
    return app
