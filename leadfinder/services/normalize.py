"""Pure helpers: website classification and duplicate-detection keys."""
from __future__ import annotations

import re
from urllib.parse import urlparse

SOCIAL_DOMAINS = ("facebook.com", "fb.com", "fb.me", "instagram.com", "linktr.ee", "wa.me",
                  "whatsapp.com", "tiktok.com", "twitter.com", "x.com", "youtube.com",
                  "business.site", "sites.google.com", "linkedin.com")


def safe_http_url(url: str | None) -> str:
    """Return the URL only if it is http(s); otherwise ''. Prevents javascript:/data: hrefs."""
    url = (url or "").strip()
    try:
        p = urlparse(url)
    except ValueError:
        return ""
    return url if p.scheme in ("http", "https") and p.netloc else ""


def classify_website(url: str | None) -> str:
    url = (url or "").strip()
    if not url:
        return "no_website"
    host = urlparse(url if "//" in url else "//" + url).netloc.lower().split("@")[-1].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    if any(host == d or host.endswith("." + d) for d in SOCIAL_DOMAINS):
        return "social_only"
    return "has_website"


def normalize_text(text: str | None) -> str:
    text = re.sub(r"['\u2019`]", "", (text or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def digits(text: str | None) -> str:
    return re.sub(r"\D", "", text or "")


def dedupe_key(name: str, phone: str = "", address: str = "") -> str:
    return normalize_text(name) + "|" + (digits(phone) or normalize_text(address))[:200]


def whatsapp_link(intl_phone: str | None) -> str:
    d = digits(intl_phone)
    return f"https://wa.me/{d}" if 7 <= len(d) <= 15 else ""


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
