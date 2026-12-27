import pytest
import requests

from leadfinder.errors import ProviderError, ProviderNotConfigured
from leadfinder.providers.base import SearchParams
from leadfinder.providers.google_places import GooglePlacesProvider


class Resp:
    def __init__(self, status, data=None, headers=None):
        self.status_code, self._d, self.headers = status, data or {}, headers or {}

    def json(self):
        return self._d


class Sess:
    def __init__(self, seq):
        self.seq, self.calls = list(seq), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((json, headers, timeout))
        item = self.seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def prov(seq, **kw):
    sleeps = []
    p = GooglePlacesProvider("KEY", session=Sess(seq), sleep=sleeps.append, min_interval=0, max_retries=3, **kw)
    return p, sleeps


P = SearchParams(category="plumber", city="Nairobi", country="Kenya", country_code="ke", keywords="24 hour",
                 radius_m=2000, center=(-1.2, 36.8))


def test_body_has_region_radius_and_keywords():
    p, _ = prov([])
    b = p.build_body(P, "tok")
    assert b["textQuery"] == "plumber 24 hour in Nairobi, Kenya" and b["regionCode"] == "KE"
    assert b["locationBias"]["circle"]["radius"] == 2000.0 and b["pageToken"] == "tok"


def test_retries_on_429_then_succeeds_with_backoff():
    p, sleeps = prov([Resp(429), Resp(503), Resp(200, {"places": [{"id": "x", "displayName": {"text": "N"}}]})])
    page = p.search_page(P)
    assert page.places[0].place_id == "x" and len(sleeps) == 2


def test_retry_after_header_is_honoured():
    p, sleeps = prov([Resp(429, headers={"Retry-After": "7"}), Resp(200, {"places": []})])
    p.search_page(P)
    assert 7 in sleeps


def test_non_retryable_error_raises_immediately():
    p, _ = prov([Resp(403, {"error": {"message": "denied"}})])
    with pytest.raises(ProviderError) as e:
        p.search_page(P)
    assert not e.value.retryable and "403" in e.value.message and len(p._session.calls) == 1


def test_gives_up_after_retries_on_timeout():
    p, _ = prov([requests.Timeout()] * 4)
    with pytest.raises(ProviderError) as e:
        p.search_page(P)
    assert e.value.retryable


def test_missing_key():
    with pytest.raises(ProviderNotConfigured):
        GooglePlacesProvider("").search_page(P)


def test_api_key_is_not_in_error_text():
    p, _ = prov([Resp(400, {"error": {"message": "bad"}})])
    with pytest.raises(ProviderError) as e:
        p.search_page(P)
    assert "KEY" not in e.value.message
