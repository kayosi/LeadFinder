"""Combined 'analyze' step: enrich -> audit -> score for a set of leads, isolating failures per lead."""
from __future__ import annotations

import logging

from ..config import Config
from ..db import Database
from ..jobs import JobContext
from ..models import Business
from .audits import audit_business
from .enrichment import enrich_business
from .scoring import rescore_lead

log = logging.getLogger(__name__)


def run_analyze_job(db: Database, config: Config, ctx: JobContext, payload: dict, **kw) -> dict:
    ids, use_psi = payload["business_ids"], bool(payload.get("psi"))
    ctx.update(total=len(ids), done=0, message="Analysing leads…")
    totals = {"analyzed": 0, "enriched": 0, "audited": 0, "failed": 0}
    errors = []
    for i, bid in enumerate(ids):
        ctx.check_cancel()
        try:
            with db.session() as s:
                b = s.get(Business, bid)
                if not b:
                    continue
                enrich_business(s, b, config, **{k: v for k, v in kw.items() if k in ("session_http", "check_url")})
                totals["enriched"] += 1
                if b.website_status == "has_website":
                    audit_business(s, b, config, psi=use_psi, **kw)
                    totals["audited"] += 1
                elif b.lead:
                    rescore_lead(s, b.lead)
                totals["analyzed"] += 1
        except Exception as e:  # noqa: BLE001 - one bad site must not stop the batch
            log.warning("Analyze failed for business %s: %s", bid, e)
            totals["failed"] += 1
            errors.append(f"{bid}: {type(e).__name__}")
        ctx.update(done=i + 1, message=f"Analysed {i + 1} of {len(ids)}")
    if errors:
        totals["errors"] = errors[:10]
    return totals
