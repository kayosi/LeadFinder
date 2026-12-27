"""LIVE integration tests. These call real external services and are SKIPPED unless credentials are set.

    GOOGLE_PLACES_API_KEY=... OSM_CONTACT_EMAIL=you@example.com PAGESPEED_API_KEY=... pytest -m live -v

They are intentionally tiny (1-2 requests each) to stay inside free quotas. They are never run by default
unless the env vars exist, and nothing here is a substitute for the mocked tests.
"""
import os

import pytest

from leadfinder.providers.base import SearchParams

pytestmark = pytest.mark.live


@pytest.mark.skipif(not os.getenv("GOOGLE_PLACES_API_KEY"), reason="GOOGLE_PLACES_API_KEY not set")
def test_live_google_places():
    from leadfinder.providers.google_places import GooglePlacesProvider
    p = GooglePlacesProvider(os.environ["GOOGLE_PLACES_API_KEY"])
    page = p.search_page(SearchParams(category="plumber", city="Dallas", region="TX", country="United States"))
    assert page.places and all(x.name and x.place_id for x in page.places)


@pytest.mark.skipif(not os.getenv("OSM_CONTACT_EMAIL"), reason="OSM_CONTACT_EMAIL not set")
def test_live_osm():
    from leadfinder.providers.osm import OpenStreetMapProvider
    p = OpenStreetMapProvider(os.environ["OSM_CONTACT_EMAIL"])
    page = p.search_page(SearchParams(category="dentist", city="Nairobi", country="Kenya"))
    assert page.requests_used == 2 and all(x.name for x in page.places)


@pytest.mark.skipif(not os.getenv("PAGESPEED_API_KEY"), reason="PAGESPEED_API_KEY not set")
def test_live_pagespeed():
    from leadfinder.services.pagespeed import run_psi
    r = run_psi("https://example.com", api_key=os.environ["PAGESPEED_API_KEY"])
    assert 0 <= r["performance"] <= 100


@pytest.mark.skipif(not os.getenv("LEADFINDER_LIVE_AUDIT_URL"), reason="LEADFINDER_LIVE_AUDIT_URL not set")
def test_live_site_audit():
    """Audits a site YOU own/are permitted to test."""
    from leadfinder.services.audits import analyze_page
    from leadfinder.services.webfetch import fetch
    res = fetch(os.environ["LEADFINDER_LIVE_AUDIT_URL"])
    assert res.status and res.status < 500
