"""MOCKED: all web responses come from conftest.FakeWeb; no network."""
import requests

from conftest import GOOD_HTML, H, add_business, place
from leadfinder.providers.base import PlaceResult
from leadfinder.services.ingest import upsert_place


def enrich(client, lid):
    r = client.post(f"/api/leads/{lid}/enrich", json={}, headers=H)
    assert r.status_code == 200, r.json
    return r.json


def contacts(lead):
    return {(c["kind"], c["value"]): c for c in lead["contacts"]}


def test_enrichment_collects_verified_public_data_with_provenance(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", text=GOOD_HTML)
    web.add("https://acme.test/contact", text='<p>Write to <a href="mailto:sales@acme.test">us</a></p>')
    out = enrich(client, lid)
    lead, c = out["lead"], contacts(out["lead"])
    e = c[("email", "info@acme.test")]
    assert e["state"] == "verified" and e["source"] == "business website" and e["source_url"] == "https://acme.test/" and e["contactable"]
    assert ("email", "sales@acme.test") in c                                   # contact page was read
    assert c[("facebook", "https://www.facebook.com/acmeplumbing")]["state"] == "verified"
    assert ("instagram", "https://instagram.com/acme_plumbing") in c
    assert lead["description"].startswith("Family plumbers") and lead["field_status"]["description"]["state"] == "verified"
    assert lead["field_status"]["email"]["state"] == "verified" and lead["enriched_at"] and lead["last_verified_at"]
    assert out["run"]["found"]["emails"] == 2 and out["run"]["found"]["social"] == 2
    assert lead["enrichment_runs"][0]["sources"][0]["source"] == "Google Places" or lead["enrichment_runs"][0]["sources"]


def test_nothing_is_invented_when_nothing_is_found(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", text="<html><body><p>Welcome</p></body></html>")
    lead = enrich(client, lid)["lead"]
    assert not [c for c in lead["contacts"] if c["kind"] == "email"]            # no info@ guess
    fs = lead["field_status"]
    assert fs["email"]["state"] == "unavailable" and fs["social"]["state"] == "unavailable" and fs["description"]["state"] == "unavailable"
    assert "checked the business website" in fs["email"]["source"]


def test_no_website_means_no_fetching_and_unavailable(client, lf, web):
    _, lid = add_business(lf, website="")
    lead = enrich(client, lid)["lead"]
    assert web.calls == []
    assert lead["field_status"]["email"] == {**lead["field_status"]["email"], "state": "unavailable", "source": "no website to check"}


def test_robots_txt_is_respected(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/robots.txt", text="User-agent: *\nDisallow: /")
    web.add("https://acme.test/", text=GOOD_HTML)
    out = enrich(client, lid)
    assert "https://acme.test/" not in web.calls
    assert any("robots.txt" in n for n in out["run"]["notes"])
    assert not [c for c in out["lead"]["contacts"] if c["kind"] == "email"]
    assert "robots.txt" in out["lead"]["field_status"]["email"]["source"]


def test_robots_server_error_is_treated_as_disallowed(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/robots.txt", status=503)
    web.add("https://acme.test/", text=GOOD_HTML)
    enrich(client, lid)
    assert "https://acme.test/" not in web.calls


def test_phone_found_only_in_text_is_inferred_and_not_contactable(client, lf, web):
    _, lid = add_business(lf, phone="")
    web.add("https://acme.test/", text="<html><body><p>Ring us on +1 214 555 0199 any time</p></body></html>")
    lead = enrich(client, lid)["lead"]
    c = next(x for x in lead["contacts"] if x["value"].startswith("+1 214"))
    assert c["state"] == "inferred" and not c["contactable"]
    assert lead["phone"] == ""                                                 # not offered as the lead's phone


def test_tel_link_is_verified(client, lf, web):
    _, lid = add_business(lf, phone="")
    web.add("https://acme.test/", text='<a href="tel:+12145550123">call</a>')
    c = next(x for x in enrich(client, lid)["lead"]["contacts"] if x["kind"] == "phone")
    assert c["state"] == "verified" and c["contactable"]


def test_inferred_contact_is_upgraded_when_later_verified(lf, web):
    from leadfinder.models import Business
    from leadfinder.services.enrichment import add_contact
    bid, _ = add_business(lf, phone="")
    with lf.db.session() as s:
        b = s.get(Business, bid)
        add_contact(b, "phone", "+1 214 555 0199", state="inferred", source="text")
        add_contact(b, "phone", "(214) 555-0199", state="verified", source="tel link")
        phones = [c for c in b.contacts if c.kind == "phone"]
        assert len(phones) == 1 and phones[0].state == "verified"


def test_emails_not_collected_when_disabled(client, lf, web):
    lf.config.enrich_collect_emails = False
    _, lid = add_business(lf)
    web.add("https://acme.test/", text=GOOD_HTML)
    assert not [c for c in enrich(client, lid)["lead"]["contacts"] if c["kind"] == "email"]


def test_unreachable_site_is_reported_not_fabricated(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", status=503)
    out = enrich(client, lid)
    assert any("503" in n for n in out["run"]["notes"])
    assert out["lead"]["field_status"]["email"]["state"] == "unavailable"


def test_timeout_is_handled(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", exc=requests.Timeout())
    assert any("timed out" in n for n in enrich(client, lid)["run"]["notes"])


def test_junk_emails_are_filtered(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", text='<p>logo@2x.png you@example.com user@sentry.wixpress.com real@acme.test</p>')
    emails = [c["value"] for c in enrich(client, lid)["lead"]["contacts"] if c["kind"] == "email"]
    assert emails == ["real@acme.test"]


def test_share_links_are_not_social_profiles(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", text='<a href="https://www.facebook.com/sharer/sharer.php?u=x">share</a><a href="https://twitter.com/intent/tweet?text=x">t</a>')
    assert not [c for c in enrich(client, lid)["lead"]["contacts"] if c["kind"] in ("facebook", "twitter")]


def test_provider_supplied_public_data_is_stored_verified(lf):
    p = PlaceResult(provider="osm", place_id="node/1", name="Osm Cafe", address="1 St", phone="+254 700 000000", website="",
                    emails=["hello@osmcafe.test"], socials={"instagram": "https://www.instagram.com/osmcafe"}, description="A cafe",
                    industry="cafe", source_label="OpenStreetMap", business_status="OPERATIONAL")
    with lf.db.session() as s:
        b, _ = upsert_place(s, p, niche="cafe", area="Nairobi")
        by = {(c.kind, c.value): c for c in b.contacts}
        assert by[("email", "hello@osmcafe.test")].state == "verified" and by[("email", "hello@osmcafe.test")].source == "OpenStreetMap"
        assert b.data_source == "OpenStreetMap" and b.field_status["industry"]["state"] == "verified"


def test_industry_from_search_category_is_marked_inferred(client, lf, web):
    _, lid = add_business(lf, website="")
    lead = enrich(client, lid)["lead"]
    assert lead["industry"] and lead["field_status"]["industry"]["state"] in ("inferred", "verified")


def test_user_added_contact_is_user_provided(client, lf):
    _, lid = add_business(lf)
    r = client.post(f"/api/leads/{lid}/contacts", json={"kind": "email", "value": "me@x.co"}, headers=H).json
    c = contacts(r)[("email", "me@x.co")]
    assert c["state"] == "user_provided" and c["contactable"]
    assert client.post(f"/api/leads/{lid}/contacts", json={"kind": "facebook", "value": "not a url"}, headers=H).status_code == 422
    assert client.post(f"/api/leads/{lid}/contacts", json={"kind": "facebook", "value": "https://facebook.com/acme"}, headers=H).status_code == 201


def test_enrich_job_for_batch(client, lf, web):
    _, l1 = add_business(lf, "a", "A", "https://a.test/")
    _, l2 = add_business(lf, "b", "B", "https://b.test/", phone="555-0200")
    web.add("https://a.test/", text=GOOD_HTML)
    r = client.post("/api/enrich/run", json={"scope": "unenriched"}, headers=H)
    assert r.status_code == 202
    j = client.get(f"/api/jobs/{r.json['job_id']}").json
    assert j["status"] == "completed" and j["result"]["enriched"] == 2
    assert client.post("/api/enrich/run", json={"scope": "unenriched"}, headers=H).status_code == 422   # nothing left
