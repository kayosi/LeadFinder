"""Scoring is pure logic over stored data: no mocking needed."""
import pytest

from conftest import H, add_business, place
from leadfinder.errors import ValidationError
from leadfinder.models import Business, WebsiteAudit
from leadfinder.services import scoring
from leadfinder.services.ingest import upsert_place


def biz(lf, pid="a", **kw):
    with lf.db.session() as s:
        b, _ = upsert_place(s, place(pid, f"Biz {pid}", **kw), niche="plumber", area="Dallas")
        return b.id


def factors(result):
    return {f["key"]: f for f in result["factors"]}


def test_no_website_is_high_and_marks_site_factors_not_applicable(lf):
    bid = biz(lf, reviews=60)
    with lf.db.session() as s:
        r = scoring.compute_score(s.get(Business, bid), scoring.get_config(s))
    f = factors(r)
    assert r["score"] >= 65 and r["category"] == "high"
    for k in ("mobile", "performance", "seo", "accessibility", "security", "broken_links"):
        assert f[k]["state"] == "not_applicable"      # excluded from the maximum, not counted as bad
    assert f["web_presence"]["points"] == 30 and any("No website" in x for x in r["reasons"])
    assert r["services"][0]["service"] == "New website build"


def test_unaudited_site_is_unknown_not_negative(lf):
    bid = biz(lf, website="https://acme.example", reviews=60)
    with lf.db.session() as s:
        r = scoring.compute_score(s.get(Business, bid), scoring.get_config(s))
    f = factors(r)
    assert f["seo"]["state"] == "unknown" and f["seo"]["points"] == 0
    assert r["confidence"]["level"] in ("low", "medium") and "Not yet known" in r["confidence"]["notes"][0]
    assert not r["services"]                          # no service is suggested without evidence
    assert r["score"] < 35


def test_audit_results_drive_score_and_services(lf):
    bid = biz(lf, website="https://acme.example", reviews=60)
    with lf.db.session() as s:
        b = s.get(Business, bid)
        b.audits.insert(0, WebsiteAudit(business=b, url="https://acme.example", is_https=False, classification="technical_issues", engine_version=2,
                                        category_scores={"mobile": {"score": 20}, "performance": {"score": 30}, "seo": {"score": 40}, "accessibility": {"score": 90}},
                                        ssl={"checked": True, "valid": False, "error": "certificate has expired"},
                                        link_check={"checked": 10, "broken": [{}, {}, {}]}, quality_score=35))
        b.web_presence = "technical_issues"
        s.flush()
        r = scoring.compute_score(b, scoring.get_config(s))
    f = factors(r)
    assert f["mobile"]["points"] == pytest.approx(8.0) and f["security"]["points"] == 5 and f["broken_links"]["points"] == 3
    assert {x["service"] for x in r["services"]} >= {"Responsive / mobile-friendly redesign", "Performance optimisation"}
    assert r["confidence"]["level"] in ("high", "medium") and r["score"] > 40


def test_inaccessible_site(lf):
    bid = biz(lf, website="https://down.example")
    with lf.db.session() as s:
        b = s.get(Business, bid)
        b.audits.insert(0, WebsiteAudit(business=b, url="x", classification="inaccessible", error="timed out", engine_version=2))
        b.web_presence = "inaccessible"
        r = scoring.compute_score(b, scoring.get_config(s))
    assert factors(r)["web_presence"]["fraction"] == 0.9 and factors(r)["seo"]["state"] == "not_applicable"


def test_closed_business_scores_zero(lf):
    bid = biz(lf, status="CLOSED_PERMANENTLY")
    with lf.db.session() as s:
        assert scoring.compute_score(s.get(Business, bid), scoring.get_config(s))["score"] == 0


def test_needs_data_category_when_confidence_low(lf):
    bid = biz(lf, website="https://acme.example", phone="", reviews=0, rating=None)
    with lf.db.session() as s:
        r = scoring.compute_score(s.get(Business, bid), scoring.get_config(s))
    assert r["category"] == "needs_data" and r["category_label"] == "Needs more data"


def test_configurable_weights_enable_and_thresholds(client, lf):
    bid = biz(lf, reviews=60)
    base = client.get("/api/leads").json["items"][0]["score"]
    r = client.put("/api/scoring", json={"weights": {"web_presence": 5}, "thresholds": {"high": 90, "medium": 50}}, headers=H)
    assert r.status_code == 200 and r.json["rescored"] == 1
    lead = client.get("/api/leads").json["items"][0]
    assert lead["score"] < base and lead["opportunity_label"] != "High opportunity"   # new weights and thresholds applied
    r = client.put("/api/scoring", json={"enabled": {"established": False, "reachable": False}}, headers=H)
    d = client.get("/api/leads/1").json["score_detail"]
    assert {f["key"]: f["state"] for f in d["factors"]}["established"] == "disabled"
    assert client.get("/api/scoring").json["config"]["weights"]["web_presence"] == 5


@pytest.mark.parametrize("bad", [{"weights": {"nope": 1}}, {"weights": {"seo": -1}}, {"weights": {"seo": "x"}},
                                 {"thresholds": {"high": 30, "medium": 40}}, {"min_confidence": 2},
                                 {"enabled": {k: False for k in scoring.FACTORS}}])
def test_invalid_scoring_config_rejected(client, bad):
    assert client.put("/api/scoring", json=bad, headers=H).status_code == 422


def test_score_history_only_on_change(client, lf):
    biz(lf)
    with lf.db.session() as s:
        from leadfinder.models import Lead, LeadScore
        from sqlalchemy import func, select
        lead = s.scalar(select(Lead))
        n = s.scalar(select(func.count(LeadScore.id)))
        scoring.rescore_lead(s, lead)
        s.flush()
        assert s.scalar(select(func.count(LeadScore.id))) == n


def test_disclaimer_present(lf):
    bid = biz(lf)
    with lf.db.session() as s:
        r = scoring.compute_score(s.get(Business, bid), scoring.get_config(s))
    assert "does not predict" in r["disclaimer"]
