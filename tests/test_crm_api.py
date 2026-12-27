from conftest import H, place
from leadfinder.services.ingest import upsert_place


def seed(lf, n=3):
    with lf.db.session() as s:
        for i in range(n):
            upsert_place(s, place(f"p{i}", f"Biz {i}", phone=f"555-010{i}", website="" if i else "https://a.com", reviews=i * 10),
                         niche="plumber", area="Dallas, TX")


def test_csrf_header_required(client, lf):
    seed(lf)
    assert client.patch("/api/leads/1", json={"status": "won"}).status_code == 403


def test_filters_sort_pagination(client, lf):
    seed(lf, 5)
    r = client.get("/api/leads?website_status=no_website&per_page=2&page=2&sort=name&dir=asc").json
    assert r["total"] == 4 and len(r["items"]) == 2 and r["page"] == 2
    assert client.get("/api/leads?q=%25").json["total"] == 0   # % is escaped, not a wildcard
    assert client.get("/api/leads?min_reviews=20").json["total"] == 3
    assert client.get("/api/leads?min_reviews=abc").status_code == 422


def test_status_update_logs_activity_and_validates(client, lf):
    seed(lf)
    assert client.patch("/api/leads/1", json={"status": "nonsense"}, headers=H).status_code == 422
    r = client.patch("/api/leads/1", json={"status": "interested", "notes": "n"}, headers=H).json
    assert r["status"] == "interested" and r["activities"][0]["type"] == "status_change"
    assert client.patch("/api/leads/999", json={"status": "won"}, headers=H).status_code == 404


def test_activities_tasks_contacts(client, lf):
    seed(lf)
    assert client.post("/api/leads/1/activities", json={"type": "call", "body": "spoke"}, headers=H).status_code == 201
    assert client.get("/api/leads/1").json["last_contacted_at"]
    assert client.post("/api/leads/1/activities", json={"type": "call", "body": ""}, headers=H).status_code == 422
    t = client.post("/api/leads/1/tasks", json={"title": "Call", "due_at": "2020-01-01T09:00:00Z"}, headers=H)
    assert t.status_code == 201 and t.json["overdue"]
    assert len(client.get("/api/tasks?view=overdue").json["items"]) == 1
    tid = t.json["id"]
    assert client.patch(f"/api/tasks/{tid}", json={"completed": True}, headers=H).json["completed_at"]
    assert client.get("/api/tasks?view=open").json["items"] == []
    before = client.get("/api/leads/1").json["score"]
    c = client.post("/api/leads/1/contacts", json={"kind": "email", "value": "a@b.co"}, headers=H)
    assert c.status_code == 201 and c.json["score"] > before
    assert client.post("/api/leads/1/contacts", json={"kind": "email", "value": "a@b.co"}, headers=H).status_code == 409
    assert client.post("/api/leads/1/contacts", json={"kind": "email", "value": "nope"}, headers=H).status_code == 422


def test_campaign_deletion_keeps_leads_and_bulk_delete(client, lf):
    seed(lf)
    cid = client.post("/api/campaigns", json={"name": "Q1"}, headers=H).json["id"]
    assert client.post("/api/campaigns", json={"name": "q1"}, headers=H).status_code == 409
    assert client.post("/api/leads/bulk", json={"ids": [1, 2], "action": "add_to_campaign", "campaign_id": cid}, headers=H).json["affected"] == 2
    assert client.get(f"/api/leads?campaign_id={cid}").json["total"] == 2
    assert client.delete(f"/api/campaigns/{cid}", headers=H).status_code == 200
    assert client.get("/api/leads").json["total"] == 3     # leads survive campaign deletion
    assert client.post("/api/leads/bulk", json={"ids": [1], "action": "delete"}, headers=H).json["affected"] == 1
    assert client.get("/api/leads").json["total"] == 2


def test_csv_export_neutralises_formulas(client, lf):
    with lf.db.session() as s:
        upsert_place(s, place("x", "=HYPERLINK(\"http://evil\")"), niche="n", area="a")
    body = client.get("/export.csv?website_status=all").data.decode()
    assert "'=HYPERLINK" in body and "\n=HYPERLINK" not in body


def test_overview_analytics_settings(client, lf):
    seed(lf)
    assert client.get("/api/overview").json["total_leads"] == 3
    assert client.get("/api/analytics").json["by_website_status"]
    r = client.put("/api/settings", json={"default_max_requests": 50, "default_website_filter": "missing"}, headers=H)
    assert r.json["settings"]["default_max_requests"] == "50"
    assert client.put("/api/settings", json={"default_max_requests": 0}, headers=H).status_code == 422
    assert client.post("/api/maintenance/rescore", json={}, headers=H).json["rescored"] == 3


def test_pages_render(client):
    for path in ["/", "/find", "/leads", "/audits", "/campaigns", "/followups", "/analytics", "/settings", "/healthz"]:
        assert client.get(path).status_code == 200, path
    assert client.get("/nope").status_code == 404


def test_bad_host_rejected(app):
    app.testing = False
    c = app.test_client()
    assert c.get("/healthz", headers={"Host": "evil.example"}).status_code == 400
    assert c.get("/healthz", headers={"Host": "localhost:5000"}).status_code == 200
