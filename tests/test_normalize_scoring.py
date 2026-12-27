import pytest

from leadfinder.services.normalize import classify_website, dedupe_key, safe_http_url, whatsapp_link


@pytest.mark.parametrize("url,expected", [
    ("", "no_website"), (None, "no_website"),
    ("https://www.facebook.com/acme", "social_only"), ("https://m.facebook.com/x", "social_only"),
    ("https://linktr.ee/acme", "social_only"), ("https://acme.business.site", "social_only"),
    ("https://acme.com", "has_website"), ("http://notfacebook.com", "has_website"),
    ("acme.com/page", "has_website"), ("https://x.com/acme", "social_only"),
])
def test_classify(url, expected):
    assert classify_website(url) == expected


def test_safe_url_blocks_js_scheme():
    assert safe_http_url("javascript:alert(1)") == ""
    assert safe_http_url("https://a.com") == "https://a.com"


def test_dedupe_key_ignores_punctuation_and_phone_format():
    assert dedupe_key("Joe's Roofing, LLC", "(713) 555-0101") == dedupe_key("joes roofing llc", "713.555.0101")


def test_whatsapp_link():
    assert whatsapp_link("+1 713-555-0101") == "https://wa.me/17135550101"
    assert whatsapp_link("12") == ""
