"""Analytics are computed from stored rows only.  MOCKED: temp SQLite."""
from datetime import timedelta

from conftest import H, place
from leadfinder.models import Lead
from leadfinder.services.ingest import upsert_place
from leadfinder.util import utcnow


def test_empty_database_has_zeros_and_no_invented_numbers(client):
    d = client.get("/api/analytics").json
    t = d["totals"]
    assert t["saved_leads"] == 0 and t["businesses_discovered"] == 0 and t["conversion_rate"] in (0, None)
    assert d["recent_activity"] == [] and d["campaigns"] == [] and d["by_industry"] == []


def test_exact_values_and_conversion(client, lf):
    with lf.db.session() as s:
        for i in range(5):
            upsert_place(s, place(f"p{i}", f"B{i}", phone=f"555-010{i}", website="" if i < 3 else "https://x.com"),
                         niche="plumber" if i < 4 else "roofer", area="Dallas, TX")
    for lid, st in ((1, "won"), (2, "won"), (3, "lost"), (4, "contacted")):
        assert client.patch(f"/api/leads/{lid}", json={"status": st}, headers=H).status_code == 200
    d = client.get("/api/analytics").json
    t = d["totals"]
    assert (t["saved_leads"], t["won"], t["lost"]) == (5, 2, 1)
    assert t["conversion_rate"] == 40.0 or t["conversion_rate"] == 0.4
    ind = {r["label"] if "label" in r else r.get("name"): r["count"] for r in d["by_industry"]}
    assert ind.get("plumber") == 4 and ind.get("roofer") == 1
    assert d["recent_activity"], "status changes are real activity"


def test_date_filter_and_validation(client, lf):
    with lf.db.session() as s:
        upsert_place(s, place("a", "Old"), niche="x", area="Dallas")
        upsert_place(s, place("b", "New"), niche="x", area="Dallas")
        old = s.query(Lead).order_by(Lead.id).first()
        old.created_at = utcnow() - timedelta(days=100)
    today = utcnow().date().isoformat()
    week = (utcnow() - timedelta(days=7)).date().isoformat()
    assert client.get("/api/analytics").json["totals"]["saved_leads"] == 2
    assert client.get(f"/api/analytics?from={week}&to={today}").json["totals"]["saved_leads"] == 1
    assert client.get("/api/analytics?from=2020-13-45").status_code == 422
    assert client.get(f"/api/analytics?from={today}&to={week}").status_code == 422
    assert client.get("/api/analytics?from=2000-01-01&to=2026-01-01").status_code == 422   # >5 years
