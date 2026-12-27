from conftest import H, place
from leadfinder.errors import ProviderError


def search(client, **kw):
    body = {"categories": ["plumber"], "cities": ["Dallas, TX"], "max_requests": 10, **kw}
    return client.post("/api/search", json=body, headers=H)


def job(client, r):
    return client.get(f"/api/jobs/{r.json['job_id']}").json


def test_search_creates_businesses_leads_and_history(client, fake):
    fake.pages = [[place("a", "Alpha Plumbing"), place("b", "Beta Plumbing", website="https://beta.com")]]
    r = search(client)
    assert r.status_code == 202
    j = job(client, r)
    assert j["status"] == "completed" and j["result"]["new"] == 2
    leads = client.get("/api/leads").json
    assert leads["total"] == 2
    by = {l["name"]: l for l in leads["items"]}
    assert by["Alpha Plumbing"]["website_status"] == "no_website" and by["Alpha Plumbing"]["score"] > by["Beta Plumbing"]["score"]
    hist = client.get("/api/searches").json["items"]
    assert hist[0]["new_businesses"] == 2 and hist[0]["status"] == "completed"


def test_pagination_follows_tokens_and_respects_request_cap(client, fake):
    fake.pages = [[place("a", "A")], [place("b", "B")], [place("c", "C")]]
    j = job(client, search(client, max_requests=2))
    assert j["result"]["requests"] == 2 and j["result"]["new"] == 2
    assert "request limit" in j["message"]


def test_rediscovery_refreshes_without_duplicates_and_keeps_crm_data(client, fake):
    fake.pages = [[place("a", "Alpha", rating=3.0)]]
    search(client)
    lead = client.get("/api/leads").json["items"][0]
    client.patch(f"/api/leads/{lead['id']}", json={"status": "interested", "notes": "hi"}, headers=H)
    fake.pages = [[place("a", "Alpha", rating=4.9, website="https://alpha.com")]]
    j = job(client, search(client, force=True))
    assert j["result"]["new"] == 0 and j["result"]["updated"] == 1
    items = client.get("/api/leads").json
    assert items["total"] == 1
    l = items["items"][0]
    assert l["rating"] == 4.9 and l["website_status"] == "has_website"
    assert l["status"] == "interested" and l["notes"] == "hi"


def test_duplicate_business_with_different_place_id_is_merged(client, fake):
    fake.pages = [[place("a", "Alpha Plumbing", phone="555-0100"), place("a2", "ALPHA plumbing", phone="(555) 0100")]]
    j = job(client, search(client))
    assert client.get("/api/leads").json["total"] == 1


def test_already_searched_is_skipped_unless_forced(client, fake):
    fake.pages = [[place("a", "A")]]
    search(client)
    n = len(fake.calls)
    j = job(client, search(client))
    assert j["result"]["skipped"] == 1 and len(fake.calls) == n
    search(client, force=True)
    assert len(fake.calls) == n + 1


def test_website_and_status_filters(client, fake):
    fake.pages = [[place("a", "NoSite"), place("b", "HasSite", website="https://hassite.example"),
                   place("c", "Social", website="https://facebook.com/c"), place("d", "Closed", status="CLOSED_PERMANENTLY")]]
    job(client, search(client, website_filter="missing"))
    names = {l["name"] for l in client.get("/api/leads").json["items"]}
    assert names == {"NoSite", "Social"}


def test_business_status_any_keeps_closed_with_zero_score(client, fake):
    fake.pages = [[place("d", "Closed", status="CLOSED_PERMANENTLY")]]
    job(client, search(client, business_status="any"))
    assert client.get("/api/leads").json["items"][0]["score"] == 0


def test_provider_failure_is_recorded(client, fake):
    fake.error = ProviderError("Google API error 403", retryable=False, code="provider_rejected")
    j = job(client, search(client))
    assert j["status"] == "failed"
    assert client.get("/api/searches").json["items"][0]["status"] == "failed"
    assert client.get("/api/leads").json["total"] == 0


def test_not_configured_is_rejected(client, fake):
    fake.configured = False
    r = search(client)
    assert r.status_code == 400 and r.json["error"]["code"] == "provider_not_configured"


def test_validation_errors(client):
    for body in ({"categories": [], "cities": ["x"]}, {"categories": ["a"]},
                 {"categories": ["a"], "cities": ["x"], "radius_m": 500},
                 {"categories": ["a"], "cities": ["x"], "latitude": 99, "longitude": 0},
                 {"categories": ["a"], "cities": ["x"], "website_filter": "bogus"},
                 {"categories": ["a"], "cities": ["x"], "max_requests": "abc"}):
        r = client.post("/api/search", json=body, headers=H)
        assert r.status_code == 422, body


def test_international_location_and_radius_params(client, fake):
    fake.pages = [[]]
    r = search(client, cities=["Nairobi"], country="Kenya", country_code="KE", latitude=-1.28, longitude=36.8, radius_m=3000)
    assert r.status_code == 202
    assert fake.calls[0][0] == "plumber in Nairobi, Kenya"


def test_estimate(client, fake):
    r = client.post("/api/search/estimate", json={"categories": ["a", "b"], "cities": ["X", "Y"]}, headers=H)
    assert r.json["searches"] == 4 and r.json["max_requests"] == 12


def test_cancel(client, lf, fake):
    from leadfinder.models import Job
    fake.pages = [[place("a", "A")]]
    with lf.db.session() as s:
        j = Job(kind="search", status="running", cancel_requested=False)
        s.add(j); s.flush(); jid = j.id
    assert client.post(f"/api/jobs/{jid}/cancel", json={}, headers=H).json["cancel_requested"] is True
