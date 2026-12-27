"""MOCKED: web responses, SSL and PageSpeed are faked (conftest.FakeWeb); no network."""
import pytest
import requests

from conftest import BAD_HTML, GOOD_HTML, H, add_business
from leadfinder.errors import ProviderError
from leadfinder.services import audits, pagespeed
from leadfinder.services import webfetch
from leadfinder.services.webfetch import UnsafeURL, parse_html


def run(client, lid, **body):
    r = client.post(f"/api/leads/{lid}/audit", json=body, headers=H)
    assert r.status_code == 200, r.json
    return r.json


def good_site(web):
    web.add("https://acme.test/", text=GOOD_HTML)
    web.add("https://acme.test/robots.txt", text="User-agent: *\nAllow: /\nSitemap: https://acme.test/sitemap.xml")
    for u in ("https://acme.test/contact", "https://acme.test/services", "https://www.facebook.com/acmeplumbing", "https://instagram.com/acme_plumbing/"):
        web.add(u, text="ok")


def test_strong_site(client, lf, web):
    _, lid = add_business(lf)
    good_site(web)
    a = run(client, lid)["audit"]
    assert a["classification"] == "strong" and a["quality_score"] >= 90
    assert all(v["score"] == 100 for v in a["category_scores"].values()), a["category_scores"]
    assert a["checks"]["ssl_valid"]["pass"] is True and a["link_check"]["checked"] == 4 and not a["link_check"]["broken"]
    assert a["category_scores"]["performance"]["source"].startswith("measured")
    assert not a["issues"]


def test_poor_site_is_needs_improvement_with_real_findings(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", text=BAD_HTML)
    a = run(client, lid)["audit"]
    assert a["classification"] == "needs_improvement" and a["quality_score"] < 80
    c = a["checks"]
    assert c["viewport"]["pass"] is False and c["title"]["pass"] is False and c["meta_description"]["pass"] is False
    assert c["h1"]["pass"] is False and c["lang"]["pass"] is False and c["form_labels"]["pass"] is False
    assert a["category_scores"]["mobile"]["score"] == 0 and a["category_scores"]["seo"]["score"] < 50
    assert any("viewport" in i.lower() for i in a["issues"])


def test_inaccessible_http_error(client, lf, web):
    bid, lid = add_business(lf)
    web.add("https://acme.test/", status=500)
    out = run(client, lid)
    a = out["audit"]
    assert a["classification"] == "inaccessible" and a["quality_score"] is None and "500" in a["error"]
    assert out["lead"]["web_presence"] == "inaccessible" and out["lead"]["web_presence_label"] == "Website inaccessible"


@pytest.mark.parametrize("exc,msg", [(requests.Timeout(), "timed out"), (requests.ConnectionError(), "Could not connect"), (UnsafeURL("URL resolves to a non-public address."), "non-public")])
def test_inaccessible_network_failures(client, lf, web, exc, msg):
    _, lid = add_business(lf)
    web.add("https://acme.test/", exc=exc)
    a = run(client, lid)["audit"]
    assert a["classification"] == "inaccessible" and msg in a["error"]


def test_http_only_site_has_technical_issues(client, lf, web):
    _, lid = add_business(lf, website="http://old.test/")
    web.add("http://old.test/", text=GOOD_HTML)
    a = run(client, lid)["audit"]
    assert a["classification"] == "technical_issues" and a["is_https"] is False
    assert a["checks"]["https"]["pass"] is False and a["checks"]["ssl_valid"]["pass"] is False


def test_invalid_certificate_is_technical_issue(client, lf, web, monkeypatch):
    monkeypatch.setattr(audits, "check_ssl", lambda host, **k: {"checked": True, "host": host, "valid": False, "error": "certificate has expired"})
    _, lid = add_business(lf)
    good_site(web)
    a = run(client, lid)["audit"]
    assert a["classification"] == "technical_issues" and "expired" in a["checks"]["ssl_valid"]["detail"]


def test_broken_links_found_and_blocked_links_not_counted(client, lf, web):
    _, lid = add_business(lf)
    html = "<html lang=en><head><title>Hello there</title></head><body><h1>x</h1>" + "".join(f'<a href="/p{i}">p{i}</a>' for i in range(5)) + \
           '<a href="https://blocked.test/">b</a><a href="https://down.test/">d</a></body></html>'
    web.add("https://acme.test/", text=html)
    for i in range(3):
        web.add(f"https://acme.test/p{i}", status=404)
    web.add("https://acme.test/p3"); web.add("https://acme.test/p4", status=200)
    web.add("https://blocked.test/", status=403)
    web.add("https://down.test/", exc=requests.ConnectionError())
    a = run(client, lid)["audit"]
    broken = {b["url"] for b in a["link_check"]["broken"]}
    assert {"https://acme.test/p0", "https://acme.test/p1", "https://acme.test/p2", "https://down.test/"} <= broken
    assert "https://blocked.test/" not in broken and a["link_check"]["unverified"] == 1       # 403 = cannot verify, not broken
    assert a["classification"] == "technical_issues"                                          # 3+ broken links


def test_link_check_respects_robots_and_limit(client, lf, web):
    lf.config.audit_max_links = 2
    _, lid = add_business(lf)
    web.add("https://acme.test/robots.txt", text="User-agent: *\nDisallow: /private")
    web.add("https://acme.test/", text='<html><body><a href="/private/a">a</a><a href="/b">b</a><a href="/c">c</a><a href="/d">d</a></body></html>')
    for p in "bcd":
        web.add(f"https://acme.test/{p}", text="ok")
    a = run(client, lid)["audit"]
    assert "https://acme.test/private/a" not in web.calls
    assert a["link_check"]["checked"] == 2 and a["link_check"]["skipped_robots"] == 1


def test_history_is_kept(client, lf, web):
    _, lid = add_business(lf)
    web.add("https://acme.test/", text=BAD_HTML)
    run(client, lid)
    web.add("https://acme.test/", text=GOOD_HTML)
    out = run(client, lid)
    hist = out["lead"]["audit_history"]
    assert len(hist) == 2 and hist[0]["quality_score"] > hist[1]["quality_score"]
    assert client.get("/api/audits").json["total"] == 2
    old = client.get(f"/api/leads/{lid}/audits/{hist[1]['id']}").json
    assert old["quality_score"] == hist[1]["quality_score"]


def test_pagespeed_results_are_stored_and_replace_markup_scores(client, lf, web, monkeypatch):
    fake = {"strategy": "mobile", "performance": 41, "accessibility": 77, "seo": 88, "best_practices": 90,
            "metrics": {"lcp_ms": 4200}, "lighthouse_version": "12.0", "source": "PageSpeed Insights API", "fetched_at": "x"}
    seen = {}
    monkeypatch.setattr(audits, "run_psi", lambda url, **k: seen.update(url=url) or fake)
    _, lid = add_business(lf)
    good_site(web)
    a = run(client, lid, psi=True)["audit"]
    cs = a["category_scores"]
    assert cs["performance"] == {"score": 41, "source": "Lighthouse (mobile) via PageSpeed Insights"}
    assert cs["accessibility"]["score"] == 77 and cs["seo"]["score"] == 88 and a["psi"]["metrics"]["lcp_ms"] == 4200
    from leadfinder.services import quota
    with lf.db.session() as s:
        assert quota.used_this_month(s, "pagespeed") == 1


def test_pagespeed_not_run_unless_requested(client, lf, web, monkeypatch):
    monkeypatch.setattr(audits, "run_psi", lambda *a, **k: pytest.fail("PSI must be opt-in"))
    _, lid = add_business(lf)
    good_site(web)
    assert run(client, lid)["audit"]["psi"] is None


def test_pagespeed_failure_does_not_fabricate_scores(client, lf, web, monkeypatch):
    def boom(*a, **k):
        raise ProviderError("PageSpeed Insights error 429 (quota exceeded)")
    monkeypatch.setattr(audits, "run_psi", boom)
    _, lid = add_business(lf)
    good_site(web)
    a = run(client, lid, psi=True)["audit"]
    assert a["psi"] is None and any("PageSpeed Insights could not run" in i for i in a["issues"])
    assert a["category_scores"]["performance"]["source"].startswith("measured")


class _Resp:
    def __init__(self, status, data):
        self.status_code, self._d = status, data

    def json(self):
        return self._d


class _Sess:
    def __init__(self, resp):
        self.resp = resp

    def get(self, url, params=None, timeout=None):
        self.params = params
        return self.resp


LH = {"lighthouseResult": {"lighthouseVersion": "12.1", "categories": {"performance": {"score": 0.52}, "accessibility": {"score": 0.9},
      "seo": {"score": 1.0}, "best-practices": {"score": 0.83}}, "audits": {"largest-contentful-paint": {"numericValue": 3456.7},
      "cumulative-layout-shift": {"numericValue": 0.1234}}}}


def test_run_psi_parses_real_response_shape_and_sends_key():
    s = _Sess(_Resp(200, LH))
    r = pagespeed.run_psi("https://x.test", api_key="K", session=s)
    assert (r["performance"], r["accessibility"], r["seo"], r["best_practices"]) == (52, 90, 100, 83)
    assert r["metrics"]["lcp_ms"] == 3457 and r["metrics"]["cls"] == 0.123 and ("key", "K") in s.params


@pytest.mark.parametrize("status,data,frag", [(429, {"error": {"message": "q"}}, "quota"), (500, {}, "500"), (200, {"nope": 1}, "unexpected")])
def test_run_psi_errors(status, data, frag):
    with pytest.raises(ProviderError) as e:
        pagespeed.run_psi("https://x.test", session=_Sess(_Resp(status, data)))
    assert frag in e.value.message


def test_run_psi_lighthouse_runtime_error():
    with pytest.raises(ProviderError):
        pagespeed.run_psi("https://x.test", session=_Sess(_Resp(200, {"lighthouseResult": {"runtimeError": {"message": "FAILED_DOCUMENT_REQUEST"}}})))


def test_audit_rejects_businesses_without_own_website(client, lf):
    _, a = add_business(lf, "n", "No Site", website="")
    _, b = add_business(lf, "s", "Social", website="https://facebook.com/x")
    assert client.post(f"/api/leads/{a}/audit", json={}, headers=H).status_code == 422
    assert client.post(f"/api/leads/{b}/audit", json={}, headers=H).status_code == 422


def test_audit_updates_web_presence_score_and_email(client, lf, web):
    _, lid = add_business(lf)
    before = client.get(f"/api/leads/{lid}").json
    assert before["web_presence"] == "not_audited"
    good_site(web)
    after = run(client, lid)["lead"]
    assert after["web_presence"] == "strong" and after["score"] != before["score"]
    assert any(c["kind"] == "email" and c["value"] == "info@acme.test" and c["state"] == "verified" for c in after["contacts"])


def test_audit_batch_job_and_unaudited_list(client, lf, web):
    add_business(lf, "a", "A", "https://acme.test/")
    add_business(lf, "b", "B", "https://b.test/", phone="555-0222")
    good_site(web)
    web.add("https://b.test/", status=404)
    assert client.get("/api/audits").json["unaudited"] == 2
    r = client.post("/api/audits/run", json={"scope": "unaudited"}, headers=H)
    j = client.get(f"/api/jobs/{r.json['job_id']}").json
    assert j["status"] == "completed" and j["result"]["audited"] == 2 and j["result"]["problems"] == 1
    d = client.get("/api/audits?classification=inaccessible").json
    assert d["total"] == 1 and d["presence"]["strong"] == 1
    assert client.get("/api/audits?classification=bogus").status_code == 422
    assert client.post("/api/audits/run", json={"scope": "unaudited"}, headers=H).status_code == 422


# ---------------------------------------------------------------- pure functions
@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1"])
def test_ssrf_blocks_private(ip):
    fam = 10 if ":" in ip else 2
    with pytest.raises(UnsafeURL):
        webfetch.assert_public_url("http://x.test/", resolver=lambda *a, **k: [(fam, 1, 6, "", (ip, 80))])


def test_ssrf_allows_public_and_rejects_scheme():
    webfetch.assert_public_url("https://x.test/", resolver=lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    with pytest.raises(UnsafeURL):
        webfetch.assert_public_url("file:///etc/passwd")


def test_check_ssl_refuses_private_host_without_connecting():
    r = audits.check_ssl("intranet.test", resolver=lambda *a, **k: [(2, 1, 6, "", ("10.0.0.1", 443))])
    assert r["checked"] is False and r["valid"] is False and "non-public" in r["error"]


def test_check_ssl_reports_expiry(monkeypatch):
    import socket, ssl, time as t

    class FakeTLS:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def getpeercert(self): return {"notAfter": time_str(t.time() + 5 * 86400), "issuer": ((("organizationName", "Test CA"),),)}
        def version(self): return "TLSv1.3"

    def time_str(ts): return t.strftime("%b %d %H:%M:%S %Y GMT", t.gmtime(ts))
    class FakeCtx:
        def wrap_socket(self, sock, server_hostname=None): return FakeTLS()
    class FakeSock:
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(ssl, "create_default_context", lambda: FakeCtx())
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: FakeSock())
    r = audits.check_ssl("ok.test", resolver=lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    assert r["valid"] is True and r["days_remaining"] in (4, 5) and r["issuer"] == "Test CA"


def test_html_facts_parser():
    h = parse_html(GOOD_HTML)
    assert h.lang == "en" and h.headings == [1, 2] and h.og_tags == 2 and h.ld_json == 1 and h.canonical == "https://acme.test/"
    assert h.social_links().keys() == {"facebook", "instagram"} and h.emails() == ["info@acme.test"]
    b = parse_html(BAD_HTML)
    assert b.imgs == 2 and b.imgs_no_alt == 2 and b.inputs_unlabelled == 1 and b.links_no_name == 1   # <a><img no alt></a> has no accessible name
