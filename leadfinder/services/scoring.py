"""Explainable, configurable opportunity score (0-100).

The score estimates how much a business could plausibly benefit from web-presence services, based on
evidence we hold. It is NOT a prediction that the business will buy.

Rules that keep it honest:
* Each factor is evaluated to a fraction 0..1 of its weight, or to "unknown" when the evidence has not been
  collected (e.g. the site has not been audited) or "not_applicable" (e.g. no website -> no mobile check).
* Unknown factors earn 0 points but never count *against* the business: they lower the data *confidence*
  and are listed as "not yet known". Not-applicable factors are removed from the maximum entirely.
* score = round(100 * earned / maximum of applicable, enabled factors).
"""
from __future__ import annotations

import copy
import json
from typing import Optional

from sqlalchemy.orm import Session

from ..errors import ValidationError
from ..models import AppSetting, Business, Lead, LeadScore

CONFIG_KEY = "scoring_config"
DISCLAIMER = ("This score estimates how much a business could benefit from web-presence services using the "
              "evidence collected so far. It does not predict whether the business will buy. Missing data is "
              "treated as unknown, not as poor quality.")

FACTORS = {
    "web_presence": {"label": "Website presence", "weight": 30,
                     "service": "New website build", "help": "No website listed, social page only, or a website that cannot be reached."},
    "mobile": {"label": "Mobile experience", "weight": 10, "service": "Responsive / mobile-friendly redesign",
               "help": "Viewport and responsiveness checks from the audit."},
    "performance": {"label": "Loading performance", "weight": 10, "service": "Performance optimisation",
                    "help": "Lighthouse performance if run, otherwise measured server response/download time and page weight."},
    "seo": {"label": "SEO fundamentals", "weight": 10, "service": "SEO fundamentals and local SEO",
            "help": "Title, meta description, headings, canonical, indexability, structured data."},
    "accessibility": {"label": "Accessibility basics", "weight": 5, "service": "Accessibility remediation",
                      "help": "Language, alt text, form labels, link/button names."},
    "security": {"label": "HTTPS and certificate", "weight": 5, "service": "HTTPS / SSL certificate fix",
                 "help": "HTTPS in use and a valid, unexpired certificate."},
    "broken_links": {"label": "Broken links", "weight": 3, "service": "Site maintenance and link repair",
                     "help": "Links on the home page that return errors."},
    "online_presence": {"label": "Wider online presence", "weight": 5, "service": "Google Business Profile and social setup",
                        "help": "Public social profiles found during enrichment."},
    "established": {"label": "Established business", "weight": 12, "service": None,
                    "help": "Review count suggests an active, operating business (commercial signal)."},
    "reachable": {"label": "Reachable", "weight": 10, "service": None,
                  "help": "A verified phone number or email is available for outreach."},
}

DEFAULT_CONFIG = {
    "weights": {k: v["weight"] for k, v in FACTORS.items()},
    "enabled": {k: True for k in FACTORS},
    "thresholds": {"high": 65, "medium": 35},
    "min_confidence": 0.5,
}


# ---------------------------------------------------------------- configuration
def get_config(session: Session) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    row = session.get(AppSetting, CONFIG_KEY)
    if row and row.value:
        try:
            stored = json.loads(row.value)
        except ValueError:
            stored = {}
        for k in ("weights", "enabled", "thresholds"):
            if isinstance(stored.get(k), dict):
                cfg[k].update({kk: vv for kk, vv in stored[k].items() if kk in cfg[k]})
        if isinstance(stored.get("min_confidence"), (int, float)):
            cfg["min_confidence"] = stored["min_confidence"]
    return cfg


def validate_config(data: dict, base: Optional[dict] = None) -> dict:
    """Validate a (possibly partial) configuration and merge it onto `base` (default: factory defaults)."""
    if not isinstance(data, dict):
        raise ValidationError("Scoring configuration must be an object.")
    cfg = copy.deepcopy(base or DEFAULT_CONFIG)
    for k, v in (data.get("weights") or {}).items():
        if k not in FACTORS:
            raise ValidationError(f"Unknown factor '{k}'.")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
            raise ValidationError(f"Weight for '{k}' must be a number between 0 and 100.")
        cfg["weights"][k] = v
    for k, v in (data.get("enabled") or {}).items():
        if k not in FACTORS:
            raise ValidationError(f"Unknown factor '{k}'.")
        cfg["enabled"][k] = bool(v)
    th = data.get("thresholds") or {}
    for k in ("high", "medium"):
        if k in th:
            if isinstance(th[k], bool) or not isinstance(th[k], (int, float)) or not 0 <= th[k] <= 100:
                raise ValidationError(f"Threshold '{k}' must be between 0 and 100.")
            cfg["thresholds"][k] = th[k]
    if cfg["thresholds"]["medium"] >= cfg["thresholds"]["high"]:
        raise ValidationError("The 'medium' threshold must be lower than the 'high' threshold.")
    if "min_confidence" in data:
        mc = data["min_confidence"]
        if isinstance(mc, bool) or not isinstance(mc, (int, float)) or not 0 <= mc <= 1:
            raise ValidationError("min_confidence must be between 0 and 1.")
        cfg["min_confidence"] = mc
    if not any(cfg["enabled"][k] and cfg["weights"][k] > 0 for k in FACTORS):
        raise ValidationError("At least one factor must be enabled with a weight above 0.")
    return cfg


def save_config(session: Session, data: dict, *, reset: bool = False) -> dict:
    cfg = validate_config(data, None if reset else get_config(session))
    row = session.get(AppSetting, CONFIG_KEY)
    if row:
        row.value = json.dumps(cfg)
    else:
        session.add(AppSetting(key=CONFIG_KEY, value=json.dumps(cfg)))
    session.flush()
    return cfg


# ---------------------------------------------------------------- factor evaluation
def _scores(audit) -> dict:
    cs = (audit.category_scores or {}) if audit else {}
    return {k: (v or {}).get("score") for k, v in cs.items()}


def _inverse(score: Optional[int]) -> Optional[float]:
    return None if score is None else max(0.0, min(1.0, (100 - score) / 100))


def evaluate(business: Business) -> dict:
    """Return {factor: (fraction|None, state, evidence)}.  state: measured|reported|unknown|not_applicable"""
    audit = business.audits[0] if business.audits else None
    has_site = business.website_status == "has_website"
    res: dict = {}

    # web presence ----------------------------------------------------------
    if business.website_status == "no_website":
        res["web_presence"] = (1.0, "reported", "No website is listed in the source data (%s)." % (business.data_source or "provider"))
    elif business.website_status == "social_only":
        res["web_presence"] = (0.8, "reported", "Only a social/link page is listed as the website (%s)." % (business.website or ""))
    elif audit is not None and business.web_presence == "inaccessible":
        res["web_presence"] = (0.9, "measured", "The website could not be loaded when audited (%s)." % (audit.error or f"HTTP {audit.status_code}"))
    else:
        res["web_presence"] = (0.0, "measured" if audit else "reported", "A working website is listed." if audit else "A website is listed (not yet audited).")

    # audit-derived website factors -----------------------------------------
    sc = _scores(audit) if audit and business.web_presence != "inaccessible" else {}
    audited = audit is not None and business.web_presence != "inaccessible"
    for key, cat, label in (("mobile", "mobile", "mobile checks"), ("performance", "performance", "performance"),
                            ("seo", "seo", "SEO checks"), ("accessibility", "accessibility", "accessibility checks")):
        if not has_site or business.web_presence == "inaccessible":
            res[key] = (None, "not_applicable", "No reachable website to assess.")
        elif not audited or sc.get(cat) is None:
            res[key] = (None, "unknown", "Not yet measured - run a website audit.")
        else:
            frac = _inverse(sc[cat])
            res[key] = (frac, "measured", f"{label.capitalize()} scored {sc[cat]}/100 in the latest audit.")
    # security + links
    if not has_site or business.web_presence == "inaccessible":
        res["security"] = (None, "not_applicable", "No reachable website to assess.")
        res["broken_links"] = (None, "not_applicable", "No reachable website to assess.")
    elif not audited:
        res["security"] = (None, "unknown", "Not yet measured - run a website audit.")
        res["broken_links"] = (None, "unknown", "Not yet measured - run a website audit.")
    else:
        ssl = audit.ssl or {}
        problems = []
        if audit.is_https is False:
            problems.append("served over HTTP only")
        if ssl.get("checked") and ssl.get("valid") is False:
            problems.append("certificate problem: " + str(ssl.get("error") or "invalid"))
        if ssl.get("checked") and ssl.get("valid") and (ssl.get("days_remaining") is not None) and ssl["days_remaining"] < 14:
            problems.append(f"certificate expires in {ssl['days_remaining']} days")
        res["security"] = (1.0 if problems else 0.0, "measured", ("Security issue: " + "; ".join(problems) + ".") if problems else "HTTPS with a valid certificate.")
        lc = audit.link_check or {}
        if lc.get("checked"):
            n = len(lc.get("broken", []))
            res["broken_links"] = (min(n / 3, 1.0), "measured", f"{n} of {lc['checked']} checked links are broken." if n else f"No broken links among {lc['checked']} checked.")
        else:
            res["broken_links"] = (None, "unknown", "Links were not checked.")

    # online presence -------------------------------------------------------
    socials = [c for c in business.contacts if c.kind in ("facebook", "instagram", "linkedin", "twitter", "youtube", "tiktok")
               and c.state in ("verified", "user_provided")]
    if business.enriched_at is None:
        res["online_presence"] = (None, "unknown", "Not yet enriched - social profiles unknown.")
    elif len(socials) >= 2:
        res["online_presence"] = (0.0, "measured", f"{len(socials)} public social profiles found.")
    else:
        res["online_presence"] = (0.8 if not socials else 0.4, "measured",
                                  "No public social profiles found on the checked pages." if not socials else "Only one public social profile found.")

    # commercial signals ----------------------------------------------------
    if business.review_count == 0 and business.rating is None:
        res["established"] = (None, "unknown", "The source provides no review data.")
    else:
        n = business.review_count
        frac = 1.0 if n >= 50 else 0.7 if n >= 15 else 0.4 if n >= 5 else 0.2 if n >= 1 else 0.0
        res["established"] = (frac, "reported", f"{n} public reviews" + (f", rated {business.rating}." if business.rating is not None else "."))
    phone = any(c.kind in ("phone", "intl_phone") and c.state in ("verified", "user_provided") for c in business.contacts)
    email = any(c.kind == "email" and c.state in ("verified", "user_provided") for c in business.contacts)
    res["reachable"] = (min((0.6 if phone else 0) + (0.4 if email else 0), 1.0), "reported",
                        "Verified " + " and ".join([x for x, ok in (("phone", phone), ("email", email)) if ok]) + " on file." if (phone or email)
                        else "No verified phone or email on file yet.")
    return res


def compute_score(business: Business, config: Optional[dict] = None) -> dict:
    cfg = config or DEFAULT_CONFIG
    if business.business_status != "OPERATIONAL":
        return {"score": 0, "category": "low", "category_label": "Not operating", "confidence": {"level": "high", "pct": 1.0, "notes": []},
                "factors": [], "reasons": [f"Business status is {business.business_status.replace('_', ' ').lower()}."],
                "services": [], "disclaimer": DISCLAIMER, "config_hash": _hash(cfg)}
    ev = evaluate(business)
    factors, earned, maximum, known_w, applicable_w = [], 0.0, 0.0, 0.0, 0.0
    for key, meta in FACTORS.items():
        w = float(cfg["weights"].get(key, meta["weight"]))
        frac, state, evidence = ev[key]
        if not cfg["enabled"].get(key, True) or w <= 0:
            factors.append({"key": key, "label": meta["label"], "weight": w, "points": 0, "state": "disabled", "evidence": "Disabled in scoring settings."})
            continue
        if state == "not_applicable":
            factors.append({"key": key, "label": meta["label"], "weight": w, "points": 0, "state": state, "evidence": evidence})
            continue
        maximum += w
        applicable_w += w
        pts = 0.0
        if frac is not None:
            pts = w * frac
            earned += pts
            known_w += w
        factors.append({"key": key, "label": meta["label"], "weight": w, "points": round(pts, 1), "fraction": None if frac is None else round(frac, 2),
                        "state": state, "evidence": evidence})
    score = round(100 * earned / maximum) if maximum else 0
    pct = known_w / applicable_w if applicable_w else 0.0
    level = "high" if pct >= 0.75 else "medium" if pct >= 0.5 else "low"
    unknown = [f["label"] for f in factors if f["state"] == "unknown"]
    notes = [f"Not yet known: {', '.join(unknown)}."] if unknown else []
    th = cfg["thresholds"]
    if pct < cfg["min_confidence"]:
        category, label = "needs_data", "Needs more data"
    elif score >= th["high"]:
        category, label = "high", "High opportunity"
    elif score >= th["medium"]:
        category, label = "medium", "Medium opportunity"
    else:
        category, label = "low", "Low opportunity"
    positives = sorted([f for f in factors if f["points"] > 0 and f["key"] not in ("established", "reachable")],
                       key=lambda f: -f["points"])
    reasons = [f["evidence"] for f in positives[:4]]
    support = [f["evidence"] for f in factors if f["key"] in ("established", "reachable") and f["points"] > 0]
    services = [{"service": FACTORS[f["key"]]["service"], "because": f["evidence"]} for f in positives
                if FACTORS[f["key"]]["service"]][:4]
    return {"score": max(0, min(100, score)), "category": category, "category_label": label,
            "confidence": {"level": level, "pct": round(pct, 2), "notes": notes},
            "factors": factors, "reasons": reasons + support[:2], "services": services,
            "disclaimer": DISCLAIMER, "config_hash": _hash(cfg)}


def _hash(cfg: dict) -> str:
    import hashlib
    return hashlib.sha1(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:8]


def rescore_lead(session: Session, lead: Lead, config: Optional[dict] = None) -> int:
    cfg = config or get_config(session)
    result = compute_score(lead.business, cfg)
    changed = lead.score != result["score"]
    lead.score, lead.score_breakdown = result["score"], result
    if changed:
        session.add(LeadScore(lead=lead, score=result["score"], breakdown=result))
    return result["score"]


def rescore_all(session: Session) -> int:
    cfg = get_config(session)
    n = 0
    for lead in session.query(Lead).all():
        rescore_lead(session, lead, cfg)
        n += 1
    return n
