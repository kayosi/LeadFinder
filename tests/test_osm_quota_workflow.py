"""OSM provider (MOCKED HTTP session), quota ledger, end-to-end workflow (MOCKED provider + web)."""
import sqlite3

import pytest
import requests

from conftest import GOOD_HTML, H, place, add_business
from leadfinder import create_app
from leadfinder.config import Config
from leadfinder.errors import ProviderError, ProviderNotConfigured
from leadfinder.migrate import upgrade
from leadfinder.providers import ProviderRegistry
from leadfinder.providers.base import SearchParams
from leadfinder.providers.osm import OpenStreetMapProvider, tags_for


class R:
    def __init__(self, status=200, data=None):
        self.status_code, self._d = status, data

    def json(self):
        if self._d is None:
            raise ValueError("bad json")
        return self._d


class Sess:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def osm(sess, contact="me@example.com", **kw):
    sleeps = []
    return OpenStreetMapProvider(contact, session=sess, sleep=sleeps.append, min_interval=0, **kw), sleeps


GEO = R(200, [{"boundingbox": ["32.6", "33.0", "-97.0", "-96.5"]}])
OVERPASS = R(200, {"elements": [
    {"type": "node", "id": 1, "lat": 32.7, "lon": -96.8, "tags": {"name": "Acme Plumbing", "craft": "plumber", "phone": "+1 214 555 0100; +1 214 555 0101",
     "website": "https://acme.test", "email": "hi@acme.test", "contact:facebook": "acmeplumbing", "addr:street": "Main", "addr:housenumber": "1", "addr:city": "Dallas"}},
    {"type": "way", "id": 2, "center": {"lat": 32.8, "lon": -96.7}, "tags": {"name": "Old Pipes", "craft": "plumber", "disused:craft": "plumber"}},
    {"type": "node", "id": 3, "tags": {"craft": "plumber"}},      # no name: skipped
]})


def test_osm_parses_results_without_inventing_data():
    sess = Sess(GEO, OVERPASS)
    p, _ = osm(sess)
    page = p.search_page(SearchParams(category="plumber", city="Dallas", region="TX"))
    assert [x.name for x in page.places] == ["Acme Plumbing", "Old Pipes"] and page.requests_used == 2 and page.next_token is None
    a, b = page.places
    assert a.place_id == "node/1" and a.phone == "+1 214 555 0100" and a.emails == ["hi@acme.test"] and a.socials == {"facebook": "https://www.facebook.com/acmeplumbing"}
    assert a.address.startswith("1 Main") and a.source_label == "OpenStreetMap"
    assert b.phone == "" and b.website == "" and b.emails == [] and b.business_status == "CLOSED_PERMANENTLY" and b.latitude == 32.8
    ua = sess.calls[0][2]["headers"]["User-Agent"]
    assert "me@example.com" in ua


def test_osm_radius_search_skips_geocoding():
    sess = Sess(OVERPASS)
    p, _ = osm(sess)
    page = p.search_page(SearchParams(category="dentist", center=(32.7, -96.8), radius_m=2000))
    assert len(sess.calls) == 1 and page.requests_used == 1 and "around:2000,32.7,-96.8" in sess.calls[0][2]["data"]["data"]


def test_osm_requires_contact_and_known_category_and_location():
    p, _ = osm(Sess(), contact="")
    assert not p.is_configured()
    with pytest.raises(ProviderNotConfigured):
        p.search_page(SearchParams(category="plumber", city="x"))
    p, _ = osm(Sess())
    with pytest.raises(ProviderError, match="no tag mapping"):
        p.search_page(SearchParams(category="quantum astrologer", city="x"))
    with pytest.raises(ProviderError, match="needs a location"):
        p.search_page(SearchParams(category="plumber"))
    with pytest.raises(ProviderError, match="could not find"):
        osm(Sess(R(200, [])))[0].search_page(SearchParams(category="plumber", city="Nowhereville"))


def test_osm_retries_then_succeeds_and_throttles_between_calls():
    sess = Sess(R(429), requests.Timeout(), GEO, OVERPASS)
    p, sleeps = osm(sess)
    assert len(p.search_page(SearchParams(category="plumber", city="Dallas")).places) == 2
    assert len(sess.calls) == 4 and len(sleeps) == 2        # a back-off sleep after each failed attempt


def test_osm_gives_up_with_retryable_error_and_rejects_4xx_immediately():
    p, _ = osm(Sess(R(503), R(503), R(503)), max_retries=2)
    with pytest.raises(ProviderError) as e:
        p.search_page(SearchParams(category="plumber", city="Dallas"))
    assert e.value.retryable
    sess = Sess(R(403))
    with pytest.raises(ProviderError):
        osm(sess)[0].search_page(SearchParams(category="plumber", city="Dallas"))
    assert len(sess.calls) == 1


def test_osm_category_mapping():
    assert tags_for("Hair Salon") == [("shop", "hairdresser")] and tags_for("emergency plumber services")[0] == ("craft", "plumber")
    assert tags_for("zzz") == []


def test_osm_provider_selectable_via_api(tmp_path, fake):
    cfg = Config(database_url=f"sqlite:///{tmp_path/'o.db'}", secret_key="x", jobs_sync=True, testing=True, google_min_interval=0, google_page_delay=0)
    reg = ProviderRegistry(cfg)
    reg.register("google_places", lambda: fake)
    reg.register("osm", lambda: osm(Sess(GEO, OVERPASS))[0])
    c = create_app(cfg, providers=reg).test_client()
    r = c.post("/api/search", json={"provider": "osm", "categories": ["plumber"], "cities": ["Dallas, TX"], "max_requests": 5}, headers=H)
    j = c.get(f"/api/jobs/{r.json['job_id']}").json
    assert j["status"] == "completed" and j["result"]["new"] == 1       # permanently-closed place filtered by default
    items = c.get("/api/leads").json["items"]
    acme = c.get(f"/api/leads/{next(l for l in items if l['name'] == 'Acme Plumbing')['id']}").json
    assert acme["data_source"] == "OpenStreetMap" and any(x["kind"] == "email" and x["value"] == "hi@acme.test" for x in acme["contacts"])
    prov = c.get("/api/meta").json["providers"]
    assert {p["name"] for p in prov} >= {"google_places", "osm"}


# ------------------------------------------------------------------ quota
def search(client, **kw):
    return client.post("/api/search", json={"categories": ["plumber"], "cities": ["Dallas, TX"], "max_requests": 10, **kw}, headers=H)


def test_quota_ledger_records_requests(client, fake):
    fake.pages = [[place("a", "A")], [place("b", "B")]]
    j = client.get(f"/api/jobs/{search(client).json['job_id']}").json
    q = client.get("/api/meta").json["quotas"]["google_places"]
    assert q["used"] == j["result"]["requests"] == 2


def test_quota_enforcement_blocks_and_caps(client, fake):
    fake.pages = [[place("a", "A")], [place("b", "B")], [place("c", "C")]]
    assert client.put("/api/quotas", json={"google_places": {"monthly_limit": 2, "enforce": True}}, headers=H).status_code == 200
    est = client.post("/api/search/estimate", json={"categories": ["plumber"], "cities": ["Dallas, TX"], "max_requests": 10}, headers=H).json
    assert est["enforced"] and est["monthly_limit"] == 2 and est["remaining"] == 2
    j = client.get(f"/api/jobs/{search(client).json['job_id']}").json          # mid-run cap at remaining quota
    assert j["result"]["requests"] == 2 and j["result"]["new"] == 2
    r = search(client, force=True)
    assert r.status_code == 409 and "monthly API request limit" in r.json["error"]["message"]


def test_quota_not_enforced_by_default_and_validated(client, fake):
    assert client.put("/api/quotas", json={"google_places": {"monthly_limit": -1}}, headers=H).status_code == 422
    assert client.put("/api/quotas", json={"bing": {"monthly_limit": 1}}, headers=H).status_code == 422
    assert client.put("/api/quotas", json={"google_places": {"monthly_limit": 1, "enforce": False}}, headers=H).status_code == 200
    fake.pages = [[place("a", "A")], [place("b", "B")]]
    assert client.get(f"/api/jobs/{search(client).json['job_id']}").json["result"]["requests"] == 2      # advisory only


def test_search_can_be_cancelled(client, fake, lf):
    fake.pages = [[place("a", "A")], [place("b", "B")]]
    j = client.get(f"/api/jobs/{search(client).json['job_id']}").json
    assert client.post(f"/api/jobs/{j['id']}/cancel", headers=H).status_code == 200
    assert client.post("/api/jobs/9999/cancel", headers=H).status_code == 404


# --------------------------------------------------------------- workflow
def test_full_workflow_search_to_conversion(client, fake, web):
    fake.pages = [[place("a", "Acme Plumbing", website="https://acme.test/"), place("b", "No Site Co", phone="555-0222")]]
    web.add("https://acme.test/", text=GOOD_HTML)
    web.add("https://acme.test/robots.txt", status=404)
    for u in ("https://acme.test/contact", "https://acme.test/services", "https://www.facebook.com/acmeplumbing", "https://instagram.com/acme_plumbing/"):
        web.add(u, text="ok")
    # 1. search + persisted results
    r = search(client)
    sid = client.get("/api/searches").json["items"][0]["id"]
    res = client.get(f"/api/searches/{sid}/results").json
    assert res["total"] == 2 and all(i["is_new"] for i in res["items"])
    by = {i["name"]: i for i in res["items"]}
    assert by["Acme Plumbing"]["web_presence"] == "not_audited" and by["No Site Co"]["web_presence"] == "no_website"
    # 2. analyze (enrich -> audit -> score)
    ids = [i["id"] for i in res["items"]]
    jr = client.post("/api/leads/bulk", json={"ids": ids, "action": "analyze"}, headers=H)
    assert jr.status_code == 202
    job = client.get(f"/api/jobs/{jr.json['job_id']}").json
    assert job["status"] == "completed"
    acme = client.get(f"/api/leads/{by['Acme Plumbing']['id']}").json
    assert acme["web_presence"] == "strong" and acme["audit_history"] and acme["score_detail"]["factors"]
    assert any(c["kind"] == "email" and c["state"] == "verified" for c in acme["contacts"])
    nosite = client.get(f"/api/leads/{by['No Site Co']['id']}").json
    assert nosite["score"] > acme["score"] and "no website" in " ".join(nosite["score_detail"]["reasons"]).lower()
    # 3. qualify, campaign, contact, record, follow-up, convert
    nid = nosite["id"]
    client.patch(f"/api/leads/{nid}", json={"status": "qualified"}, headers=H)
    cid = client.post("/api/campaigns", json={"name": "Dallas plumbers", "target_industries": ["plumber"]}, headers=H).json["id"]
    client.post(f"/api/campaigns/{cid}/leads", json={"lead_ids": [nid]}, headers=H)
    client.post(f"/api/leads/{nid}/activities", json={"type": "call", "body": "Left voicemail", "outcome": "no_answer", "campaign_id": cid}, headers=H)
    t = client.post(f"/api/leads/{nid}/tasks", json={"title": "Call again", "due_at": "2099-02-01T10:00:00Z", "campaign_id": cid}, headers=H).json
    client.post(f"/api/leads/{nid}/activities", json={"type": "call", "body": "Interested!", "outcome": "positive", "campaign_id": cid}, headers=H)
    client.patch(f"/api/tasks/{t['id']}", json={"completed": True, "completion_note": "spoke"}, headers=H)
    client.post(f"/api/campaigns/{cid}/leads/{nid}/convert", json={"set_won": True}, headers=H)
    c = client.get(f"/api/campaigns/{cid}").json["campaign"]
    assert (c["lead_count"], c["attempts"], c["responded"], c["converted"], c["conversion_rate"]) == (1, 2, 1, 1, 100.0)
    assert client.get(f"/api/leads/{nid}").json["status"] == "won"
    ov = client.get("/api/overview").json
    assert ov["total_leads"] == 2 and any(s["key"] == "won" and s["lead_count"] == 1 for s in ov["stages"])
    assert client.get("/api/analytics").status_code == 200


def test_analyze_isolates_per_lead_failures(client, lf, web):
    _, ok = add_business(lf, "a", "Good", "https://acme.test/")
    _, bad = add_business(lf, "b", "Bad", "https://bad.test/", phone="555-0222")
    web.add("https://acme.test/", text=GOOD_HTML)
    web.add("https://acme.test/robots.txt", status=404)
    for u in ("https://acme.test/contact", "https://acme.test/services", "https://www.facebook.com/acmeplumbing", "https://instagram.com/acme_plumbing/"):
        web.add(u, text="ok")
    web.add("https://bad.test/", exc=requests.ConnectionError())
    jr = client.post("/api/leads/bulk", json={"ids": [ok, bad], "action": "analyze"}, headers=H)
    job = client.get(f"/api/jobs/{jr.json['job_id']}").json
    assert job["status"] == "completed"
    assert client.get(f"/api/leads/{ok}").json["web_presence"] == "strong"
    assert client.get(f"/api/leads/{bad}").json["web_presence"] == "inaccessible"


# -------------------------------------------------------------- persistence
def test_data_persists_across_app_restart(tmp_path, fake):
    url = f"sqlite:///{tmp_path/'p.db'}"
    mk = lambda: create_app(Config(database_url=url, secret_key="x", jobs_sync=True, testing=True), providers=_reg(fake))   # noqa: E731
    app = mk()
    c = app.test_client()
    with app.extensions["lf"].db.session() as s:
        from leadfinder.services.ingest import upsert_place
        upsert_place(s, place("a", "Persist Me"), niche="plumber", area="Dallas")
    c.patch("/api/leads/1", json={"status": "qualified", "tags": ["keep"], "priority": "high"}, headers=H)
    cid = c.post("/api/campaigns", json={"name": "Keep"}, headers=H).json["id"]
    c.post(f"/api/campaigns/{cid}/leads", json={"lead_ids": [1]}, headers=H)
    c.post("/api/leads/1/tasks", json={"title": "t", "due_at": "2099-01-01T00:00:00Z"}, headers=H)
    c.put("/api/scoring", json={"thresholds": {"high": 70}}, headers=H)
    app.extensions["lf"].db.dispose()
    c2 = mk().test_client()
    l = c2.get("/api/leads/1").json
    assert l["status"] == "qualified" and l["tags"] == ["keep"] and l["priority"] == "high" and l["campaigns"][0]["name"] == "Keep"
    assert len(c2.get("/api/tasks").json["items"]) == 1
    assert c2.get("/api/scoring").json["config"]["thresholds"]["high"] == 70


def _reg(fake):
    reg = ProviderRegistry(Config(secret_key="x"))
    reg.register("google_places", lambda: fake)
    return reg


# --------------------------------------------------------------- migration 0001 -> 0002
def test_migration_0002_maps_statuses_and_campaigns(tmp_path):
    p = tmp_path / "m.db"
    url = f"sqlite:///{p}"
    upgrade(url, "0001")
    con = sqlite3.connect(p)
    con.execute("PRAGMA foreign_keys=OFF")
    cols = [r[1] for r in con.execute("pragma table_info(leads)")]
    assert "campaign_id" in cols and "priority" not in cols
    T = "2024-01-01"
    con.execute("INSERT INTO campaigns(id,name,status,created_at,updated_at) VALUES (1,'Old camp','active',?,?)", (T, T))
    for i, st in enumerate(["called - no answer", "called - not interested", "meeting booked", "won", "weird"], start=1):
        con.execute("INSERT INTO businesses(id,provider,provider_place_id,name,dedupe_key,website_status,review_count,business_status,first_seen_at,last_seen_at,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (i, "g", f"p{i}", f"Biz{i}", f"k{i}", "no_website", 0, "OPERATIONAL", T, T, T, T))
        con.execute("INSERT INTO leads(id,business_id,status,notes,campaign_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?)", (i, i, st, "", 1 if i == 1 else None, T, T))
    con.execute("INSERT INTO search_history(id,provider,signature,query_text,website_filter,business_status_filter,status,pages,requests_used,results_found,new_businesses,updated_businesses,created_at) "
                "VALUES (1,'google_places','s','q','any','any','completed',1,7,0,0,0,?)", (T,))
    con.commit(); con.close()
    upgrade(url)
    con = sqlite3.connect(p)
    got = dict(con.execute("select id,status from leads"))
    assert got == {1: "contacted", 2: "lost", 3: "interested", 4: "won", 5: "new"}
    assert con.execute("select count(*) from pipeline_stages").fetchone()[0] == 7
    assert con.execute("select lead_id,campaign_id,state from campaign_members").fetchall() == [(1, 1, "not_contacted")]
    assert con.execute("select sum(requests) from api_usage where provider='google_places'").fetchone()[0] == 7
    assert con.execute("select count(*) from activities where type='system' and body like '%tatus%'").fetchone()[0] >= 4
    assert "campaign_id" not in [r[1] for r in con.execute("pragma table_info(leads)")]
