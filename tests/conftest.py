import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPEN_BROWSER", "false")

from leadfinder import create_app  # noqa: E402
from leadfinder.config import Config  # noqa: E402
from leadfinder.providers import ProviderRegistry  # noqa: E402
from leadfinder.providers.base import DiscoveryProvider, PlaceResult, ProviderPage  # noqa: E402

H = {"X-Requested-With": "LeadFinder"}


class FakeProvider(DiscoveryProvider):
    """Deterministic provider returning scripted pages."""
    name = "google_places"
    label = "Fake"
    supports_radius = True

    def __init__(self):
        self.pages = []          # list of list[PlaceResult]; one entry per page
        self.calls = []
        self.configured = True
        self.error = None

    def is_configured(self):
        return self.configured

    def search_page(self, params, page_token=None):
        self.calls.append((params.text_query(), page_token))
        if self.error:
            raise self.error
        idx = int(page_token or 0)
        places = self.pages[idx] if idx < len(self.pages) else []
        nxt = str(idx + 1) if idx + 1 < len(self.pages) else None
        return ProviderPage(places=places, next_token=nxt)


def place(pid, name, phone="555-0100", website="", status="OPERATIONAL", reviews=10, rating=4.5, addr="1 Main St, Dallas, TX"):
    return PlaceResult(provider="google_places", place_id=pid, name=name, address=addr, phone=phone,
                       intl_phone="+1 " + phone, website=website, rating=rating, review_count=reviews,
                       maps_url="https://maps.google.com/?cid=" + pid, business_status=status,
                       address_parts={"city": "Dallas", "region": "TX", "country": "United States"})


@pytest.fixture()
def fake():
    return FakeProvider()


@pytest.fixture()
def app(tmp_path, fake):
    cfg = Config(database_url=f"sqlite:///{tmp_path/'t.db'}", secret_key="x", jobs_sync=True, testing=True,
                 google_page_delay=0, google_min_interval=0)
    reg = ProviderRegistry(cfg)
    reg.register("google_places", lambda: fake)
    app = create_app(cfg, providers=reg)
    app.testing = True
    yield app
    app.extensions["lf"].db.dispose()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def lf(app):
    return app.extensions["lf"]


# ---------------------------------------------------------------------------------------------
# Mocked external web: NOTHING here touches the network. Live tests live in test_live_integration.py.
# ---------------------------------------------------------------------------------------------
from leadfinder.services import audits as _audits, enrichment as _enrichment  # noqa: E402
from leadfinder.services.webfetch import FetchResult  # noqa: E402


class FakeWeb:
    """URL router standing in for leadfinder.services.webfetch.fetch."""

    def __init__(self):
        self.routes, self.calls = {}, []

    def add(self, url, status=200, text="", ttfb=120, total=400, size=None, exc=None, final=None, headers=None):
        self.routes[url] = dict(status=status, text=text, ttfb=ttfb, total=total, size=size, exc=exc, final=final or url, headers=headers or {})
        return self

    def __call__(self, url, *, timeout=None, max_bytes=0, session=None, check_url=None, method="GET", read_body=True):
        self.calls.append(url)
        r = self.routes.get(url)
        if r is None:
            r = dict(status=404, text="", ttfb=50, total=60, size=0, exc=None, final=url, headers={})
        if r["exc"]:
            raise r["exc"]
        text = r["text"] if (read_body and method == "GET") else ""
        return FetchResult(r["status"], r["final"], text, r["headers"], r["ttfb"], r["total"], r["size"] if r["size"] is not None else len(text))


@pytest.fixture()
def web(monkeypatch):
    w = FakeWeb()
    monkeypatch.setattr(_audits, "fetch", w)
    monkeypatch.setattr(_enrichment, "fetch", w)
    monkeypatch.setattr(_audits, "check_ssl", lambda host, **k: {"checked": True, "host": host, "valid": True, "error": None,
                                                                 "not_after": "2030-01-01", "days_remaining": 400, "issuer": "Test CA", "protocol": "TLSv1.3"})
    return w


GOOD_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Acme Plumbing Dallas</title>
<meta name="description" content="Family plumbers serving Dallas since 1999 with 24 hour emergency repairs.">
<meta name="viewport" content="width=device-width, initial-scale=1"><link rel="canonical" href="https://acme.test/">
<meta property="og:title" content="Acme"><meta property="og:description" content="x"><script type="application/ld+json">{}</script></head>
<body><h1>Acme Plumbing</h1><h2>Services</h2><a href="tel:+12145550123">Call us</a><a href="mailto:Info@Acme.test">Email</a>
<a href="https://www.facebook.com/acmeplumbing">Facebook</a><a href="https://instagram.com/acme_plumbing/">IG</a>
<a href="/contact">Contact</a><a href="/services">Services</a><img src="a.png" alt="van"></body></html>"""
BAD_HTML = "<html><head></head><body><p>hello</p><img src=a.png><a href='/x'><img src=b.png></a><form><input name=q></form></body></html>"


def add_business(lf, pid="w", name="Web Biz", website="https://acme.test/", **kw):
    from leadfinder.services.ingest import upsert_place
    with lf.db.session() as s:
        b, _ = upsert_place(s, place(pid, name, website=website, **kw), niche="plumber", area="Dallas, TX")
        return b.id, b.lead.id
