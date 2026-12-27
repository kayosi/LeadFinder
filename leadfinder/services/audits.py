"""Website audits built from things we actually measure. Nothing is estimated or invented:
every check is pass / fail / not_checked, and category scores are computed only from checks that ran."""
from __future__ import annotations

import logging
import socket
import ssl
import time
from typing import Callable, Optional
from urllib.parse import urlparse

import requests
from sqlalchemy.orm import Session

from ..config import Config
from ..db import Database
from ..errors import ProviderError, ValidationError
from ..jobs import JobContext
from ..models import Business, ContactDetail, WebsiteAudit
from ..util import utcnow
from . import quota
from .normalize import safe_http_url
from .pagespeed import run_psi
from .scoring import rescore_lead
from .webfetch import (FetchResult, RobotsChecker, UnsafeURL, assert_public_url, fetch, parse_html, USER_AGENT)

log = logging.getLogger(__name__)
ENGINE_VERSION = 2
CATEGORY_WEIGHTS = {"technical": 25, "seo": 25, "accessibility": 15, "mobile": 15, "performance": 20}
CATEGORY_LABELS = {"technical": "Technical health", "seo": "SEO fundamentals", "accessibility": "Accessibility basics",
                   "mobile": "Mobile readiness", "performance": "Performance"}
CLASSIFICATION_LABELS = {"no_website": "No website", "inaccessible": "Website inaccessible",
                         "needs_improvement": "Website needs improvement", "technical_issues": "Website has technical issues",
                         "strong": "Strong online presence", "not_audited": "Not yet audited"}


# ------------------------------------------------------------------ SSL
def check_ssl(host: str, port: int = 443, *, timeout: float = 8, resolver=socket.getaddrinfo) -> dict:
    """Validate the TLS certificate the way a browser would (chain + hostname + expiry)."""
    out = {"checked": True, "host": host, "valid": False, "error": None, "not_after": None, "days_remaining": None,
           "issuer": None, "protocol": None}
    try:
        assert_public_url(f"https://{host}:{port}/", resolver=resolver)
        ip = resolver(host, port, proto=socket.IPPROTO_TCP)[0][4][0]
        ctx = ssl.create_default_context()
        with socket.create_connection((ip, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
                out["protocol"] = tls.version()
        out["valid"] = True
        exp = ssl.cert_time_to_seconds(cert["notAfter"])
        out["not_after"] = time.strftime("%Y-%m-%d", time.gmtime(exp))
        out["days_remaining"] = int((exp - time.time()) // 86400)
        issuer = dict(x[0] for x in cert.get("issuer", ()))
        out["issuer"] = issuer.get("organizationName") or issuer.get("commonName")
        if out["days_remaining"] < 0:
            out["valid"], out["error"] = False, "certificate has expired"
    except ssl.SSLCertVerificationError as e:
        out["error"] = (e.verify_message or str(e))[:200]
    except UnsafeURL as e:
        out["checked"], out["error"] = False, str(e)
    except (OSError, ssl.SSLError) as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        out["checked"] = not isinstance(e, (socket.timeout, TimeoutError))
    return out


# ------------------------------------------------------------------ scoring of individual checks
def _chk(passed: Optional[bool], label: str, detail: str = "") -> dict:
    return {"pass": passed, "label": label, "detail": detail}


def _category(checks: dict, weights: dict) -> Optional[int]:
    """Weighted pass rate over checks that were actually measured; None if none were."""
    earned = total = 0.0
    for key, w in weights.items():
        c = checks.get(key)
        if c is None or c["pass"] is None:
            continue
        total += w
        earned += w * (1.0 if c["pass"] is True else float(c["pass"]) if isinstance(c["pass"], float) else 0.0)
    return round(100 * earned / total) if total else None


def _perf_from_measurements(fr: FetchResult, max_bytes: int) -> int:
    def lin(v, good, bad):
        return max(0.0, min(1.0, (bad - v) / (bad - good)))
    size = max(fr.bytes, max_bytes if fr.truncated else 0)
    parts = [lin(fr.ttfb_ms, 800, 3000), lin(fr.total_ms, 2000, 8000), lin(size, 1_000_000, 5_000_000)]
    return round(100 * sum(parts) / len(parts))


def analyze_page(html_facts, fr: FetchResult, *, robots_present: Optional[bool], ssl_result: Optional[dict],
                 link_result: Optional[dict], is_https: bool, psi: Optional[dict], max_bytes: int) -> tuple:
    """Return (checks, category_scores). `html_facts` may be None when the body was not HTML."""
    h = html_facts
    checks: dict = {
        "reachable": _chk(fr.status < 400, "Website loads successfully", f"HTTP {fr.status}"),
        "https": _chk(is_https, "Served over HTTPS", fr.final_url),
        "ssl_valid": _chk(None, "Valid SSL certificate", "Not checked") if not ssl_result or not ssl_result.get("checked")
        else _chk(ssl_result["valid"], "Valid SSL certificate",
                  (f"expires {ssl_result['not_after']} ({ssl_result['days_remaining']} days)" if ssl_result["valid"] else str(ssl_result["error"]))),
        "broken_links": _chk(None, "No broken links on the home page", "Not checked") if not link_result or not link_result.get("checked")
        else _chk(not link_result["broken"], "No broken links on the home page",
                  f"{len(link_result['broken'])} broken of {link_result['checked']} checked" + (
                      f" ({link_result['unverified']} could not be verified)" if link_result.get("unverified") else "")),
    }
    if h is not None:
        vp = h.viewport
        checks.update({
            "viewport": _chk(bool(vp), "Mobile viewport meta tag", vp or "missing"),
            "viewport_width": _chk(("width=device-width" in vp) if vp else False, "Viewport adapts to device width", vp or "missing"),
            "zoom_allowed": _chk(not ("user-scalable=no" in vp or "maximum-scale=1" in vp.replace(" ", "")) if vp else None, "Pinch-zoom not disabled", vp),
            "title": _chk(len(h.title.strip()) >= 5, "Page title present", h.title.strip()[:80] or "missing"),
            "meta_description": _chk(bool(h.meta_description), "Meta description present", h.meta_description[:100] or "missing"),
            "h1": _chk(h.headings.count(1) == 1, "Exactly one H1 heading", f"{h.headings.count(1)} found"),
            "canonical": _chk(bool(h.canonical), "Canonical URL declared", h.canonical or "missing"),
            "indexable": _chk("noindex" not in h.robots_meta, "Page is indexable (no noindex)", h.robots_meta or "no robots meta"),
            "social_tags": _chk(h.og_tags >= 2, "Open Graph social preview tags", f"{h.og_tags} found"),
            "structured_data": _chk(h.ld_json > 0, "Structured data (JSON-LD)", f"{h.ld_json} block(s)"),
            "robots_txt": _chk(robots_present, "robots.txt / sitemap available", "") if robots_present is not None else _chk(None, "robots.txt / sitemap available", "Not checked"),
            "lang": _chk(bool(h.lang), "Page language declared", h.lang or "missing"),
            "alt_text": _chk(None if h.imgs == 0 else 1.0 - (h.imgs_no_alt / h.imgs) if h.imgs_no_alt else True, "Images have alt text",
                             f"{h.imgs_no_alt} of {h.imgs} missing") if h.imgs else _chk(None, "Images have alt text", "No images on the page"),
            "form_labels": _chk(h.inputs_unlabelled == 0, "Form fields have labels", f"{h.inputs_unlabelled} of {h.inputs} unlabelled") if h.inputs else _chk(None, "Form fields have labels", "No form fields"),
            "link_names": _chk(h.links_no_name == 0, "Links have accessible names", f"{h.links_no_name} without text"),
            "button_names": _chk(h.buttons_no_name == 0, "Buttons have accessible names", f"{h.buttons_no_name} without text") if h.buttons else _chk(None, "Buttons have accessible names", "No buttons"),
            "heading_order": _chk(bool(h.headings) and h.headings[0] == 1 and all(b - a <= 1 for a, b in zip(h.headings, h.headings[1:])),
                                  "Logical heading order", "".join(str(x) for x in h.headings[:12]) or "no headings"),
            "contact_info": _chk(bool(h.tel_links or h.emails() or h.has_form), "Contact details or form on home page", ""),
        })
    scores: dict = {}
    scores["technical"] = {"score": _category(checks, {"reachable": 30, "https": 20, "ssl_valid": 25, "broken_links": 25}), "source": "measured checks"}
    if h is not None:
        scores["mobile"] = {"score": _category(checks, {"viewport": 50, "viewport_width": 30, "zoom_allowed": 20}), "source": "markup checks (heuristic)"}
        scores["seo"] = {"score": _category(checks, {"title": 20, "meta_description": 15, "h1": 15, "canonical": 10, "indexable": 15,
                                                      "social_tags": 5, "structured_data": 5, "robots_txt": 5, "lang": 5}), "source": "markup checks"}
        scores["accessibility"] = {"score": _category(checks, {"lang": 20, "alt_text": 25, "form_labels": 25, "link_names": 15, "button_names": 10, "heading_order": 5}),
                                   "source": "markup checks (basic - not a full WCAG audit)"}
    else:
        for k in ("mobile", "seo", "accessibility"):
            scores[k] = {"score": None, "source": None}
    if fr.status < 400:
        scores["performance"] = {"score": _perf_from_measurements(fr, max_bytes), "source": "measured: one page load (server response, download time, size)"}
    else:
        scores["performance"] = {"score": None, "source": None}
    if psi:
        for ours, theirs in (("performance", "performance"), ("accessibility", "accessibility"), ("seo", "seo")):
            if psi.get(theirs) is not None:
                scores[ours] = {"score": psi[theirs], "source": f"Lighthouse ({psi['strategy']}) via PageSpeed Insights"}
    return checks, scores


def classify(*, reachable: bool, checks: dict, link_result: Optional[dict], quality: Optional[int]) -> str:
    """Fact-based: not loading -> inaccessible; no HTTPS / bad certificate / 3+ broken links -> technical issues."""
    if not reachable:
        return "inaccessible"
    technical = (checks["https"]["pass"] is False or checks["ssl_valid"]["pass"] is False
                 or len((link_result or {}).get("broken", [])) >= 3)
    if technical:
        return "technical_issues"
    return "strong" if quality is not None and quality >= 80 else "needs_improvement"


# ------------------------------------------------------------------ link check
def check_links(base_url: str, facts, *, robots: RobotsChecker, config: Config, session, check_url, budget_s: float = 20.0) -> dict:
    links = facts.internal_links(base_url)
    links.sort(key=lambda x: not x[2])                       # internal links first
    out = {"checked": 0, "broken": [], "unverified": 0, "skipped_robots": 0, "candidates": len(links)}
    deadline = time.monotonic() + budget_s
    for url, text, internal in links:
        if out["checked"] >= config.audit_max_links or time.monotonic() > deadline:
            break
        if internal and not robots.allowed(url):
            out["skipped_robots"] += 1
            continue
        try:
            r = fetch(url, timeout=5, max_bytes=0, session=session, check_url=check_url, read_body=False)
        except UnsafeURL:
            continue                                         # not a public host: do not touch it, do not count it
        except requests.Timeout:
            out["checked"] += 1
            out["unverified"] += 1
            continue
        except requests.RequestException as e:
            out["checked"] += 1
            out["broken"].append({"url": url, "text": text[:60], "status": None, "error": type(e).__name__})
            continue
        out["checked"] += 1
        if r.status in (404, 410) or r.status >= 500:
            out["broken"].append({"url": url, "text": text[:60], "status": r.status})
        elif r.status in (401, 403, 405, 429, 999):
            out["unverified"] += 1                           # bot-blocked, not provably broken
    return out


# ------------------------------------------------------------------ orchestration
def set_web_presence(business: Business) -> None:
    if business.website_status in ("no_website", "social_only"):
        business.web_presence = "no_website"
    elif business.audits:
        business.web_presence = business.audits[0].classification or "not_audited"
    else:
        business.web_presence = "not_audited"


def audit_business(session: Session, business: Business, config: Config, *, psi: bool = False, session_http=None,
                   check_url: Optional[Callable] = None, ssl_checker: Optional[Callable] = None,
                   psi_runner: Optional[Callable] = None) -> WebsiteAudit:
    check_url, ssl_checker, psi_runner = check_url or assert_public_url, ssl_checker or check_ssl, psi_runner or run_psi
    if business.website_status != "has_website" or not safe_http_url(business.website):
        raise ValidationError("This business has no website of its own to audit.")
    url = safe_http_url(business.website)
    error, fr, facts, ssl_res, link_res, psi_res, psi_error = None, None, None, None, None, None, None
    robots_present = None
    try:
        fr = fetch(url, timeout=config.audit_timeout, max_bytes=config.audit_max_bytes, session=session_http, check_url=check_url)
        if fr.text:
            facts = parse_html(fr.text)
    except UnsafeURL as e:
        error = str(e)
    except requests.Timeout:
        error = "The website timed out."
    except requests.RequestException as e:
        error = f"Could not connect: {type(e).__name__}"

    if fr is None or fr.status >= 400:
        if fr is not None:
            error = f"The website returned HTTP {fr.status}."
        audit = WebsiteAudit(business=business, url=url, final_url=fr.final_url if fr else None, status_code=fr.status if fr else None,
                             response_ms=fr.total_ms if fr else None, is_https=url.startswith("https://") if fr is None else fr.final_url.startswith("https://"),
                             classification="inaccessible", quality_score=None, error=error, engine_version=ENGINE_VERSION,
                             checks={"reachable": _chk(False, "Website loads successfully", error or "")},
                             issues=[error or "Website could not be loaded"], category_scores={})
    else:
        final = fr.final_url
        host = urlparse(final).hostname or ""
        is_https = final.startswith("https://")
        robots = RobotsChecker(lambda u: fetch(u, timeout=5, max_bytes=100_000, session=session_http, check_url=check_url))
        origin = f"{urlparse(final).scheme}://{urlparse(final).netloc}"
        robots.allowed(final)                                  # loads robots.txt once (cached)
        robots_present = robots.found.get(origin)
        if robots_present is False and robots.sitemaps.get(origin):
            robots_present = True
        if is_https:
            ssl_res = ssl_checker(host)
        else:
            ssl_res = {"checked": True, "valid": False, "error": "site is not served over HTTPS", "host": host}
        if facts is not None:
            link_res = check_links(final, facts, robots=robots, config=config, session=session_http, check_url=check_url)
        if psi:
            try:
                psi_res = psi_runner(final, api_key=config.pagespeed_api_key, timeout=config.pagespeed_timeout)
                quota.record(session, "pagespeed")
            except ProviderError as e:
                psi_error = e.message
        checks, scores = analyze_page(facts, fr, robots_present=robots_present, ssl_result=ssl_res, link_result=link_res,
                                      is_https=is_https, psi=psi_res, max_bytes=config.audit_max_bytes)
        measured = {k: v["score"] for k, v in scores.items() if v["score"] is not None}
        tw = sum(CATEGORY_WEIGHTS[k] for k in measured)
        quality = round(sum(CATEGORY_WEIGHTS[k] * s for k, s in measured.items()) / tw) if tw else None
        cls = classify(reachable=True, checks=checks, link_result=link_res, quality=quality)
        issues = [c["label"] + (f" ({c['detail']})" if c["detail"] and c["pass"] is not True else "")
                  for c in checks.values() if c["pass"] is False or (isinstance(c["pass"], float) and c["pass"] < 0.9)]
        if psi_error:
            issues.append("PageSpeed Insights could not run: " + psi_error)
        audit = WebsiteAudit(
            business=business, url=url, final_url=final, status_code=fr.status, response_ms=fr.total_ms, is_https=is_https,
            title=(facts.title.strip()[:500] if facts else None),
            meta_description=((facts.meta_description or facts.og_description)[:1000] if facts else None), checks=checks,
            category_scores=scores, quality_score=quality, classification=cls, ssl=ssl_res, link_check=link_res, psi=psi_res,
            issues=issues, engine_version=ENGINE_VERSION, error=None)
        if facts:
            from .enrichment import absorb_emails_from_page  # optional: audits that see a mailto also help enrichment
            absorb_emails_from_page(business, facts, final, config)
    session.add(audit)
    session.flush()
    if audit not in business.audits:
        business.audits.insert(0, audit)
    set_web_presence(business)
    if business.lead:
        rescore_lead(session, business.lead)
    return audit


def run_audit_job(db: Database, config: Config, ctx: JobContext, payload: dict, **kw) -> dict:
    ids, use_psi = payload["business_ids"], bool(payload.get("psi"))
    ctx.update(total=len(ids), done=0, message="Auditing websites…")
    ok = problems = skipped = 0
    for i, bid in enumerate(ids):
        ctx.check_cancel()
        with db.session() as s:
            b = s.get(Business, bid)
            if b and b.website_status == "has_website":
                a = audit_business(s, b, config, psi=use_psi, **kw)
                if a.classification in ("inaccessible", "technical_issues"):
                    problems += 1
                else:
                    ok += 1
            else:
                skipped += 1
        ctx.update(done=i + 1, message=f"Audited {i + 1} of {len(ids)}")
    return {"audited": ok + problems, "problems": problems, "skipped": skipped}
