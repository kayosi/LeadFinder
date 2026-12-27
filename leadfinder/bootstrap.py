"""Start-up housekeeping: default user, interrupted jobs, missing scores."""
from __future__ import annotations

import logging

from sqlalchemy import select

from .db import Database
from .jobs import JobRunner
from .models import Lead, User
from .services.scoring import get_config, rescore_lead

log = logging.getLogger(__name__)


def bootstrap(db: Database, runner: JobRunner, config=None) -> None:
    n = runner.recover_interrupted()
    if n:
        log.warning("Marked %d interrupted job(s)", n)
    with db.session() as s:
        if s.scalar(select(User.id).limit(1)) is None:
            s.add(User(email="local@leadfinder.local", name="Local user", role="owner"))
        if config is not None and config.admin_email and config.admin_password:
            from .auth import create_or_update_user
            if s.scalar(select(User.id).where(User.email == config.admin_email, User.password_hash.is_not(None))) is None:
                create_or_update_user(s, config.admin_email, config.admin_password, "owner")
                log.warning("Created owner account %s from ADMIN_EMAIL/ADMIN_PASSWORD. Remove ADMIN_PASSWORD from the environment now.", config.admin_email)
        pending = s.scalars(select(Lead).where(Lead.score.is_(None))).all()
        cfg = get_config(s)
        for lead in pending:
            rescore_lead(s, lead, cfg)
        if pending:
            log.info("Scored %d lead(s)", len(pending))
