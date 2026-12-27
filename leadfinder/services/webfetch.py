"""Safe, polite web fetching shared by enrichment and auditing.

* SSRF guard: only public http(s) hosts, validated at every redirect hop.
* Bounded: timeouts, redirect limit, body size limit.
* Polite: identifies itself, honours robots.txt for anything beyond a single page load.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from .normalize import EMAIL_RE

log = logging.getLogger(__name__)
USER_AGENT = "LeadFinderBot/2.0 (website review for a local business directory; respects robots.txt)"
MAX_REDIRECTS = 5


class UnsafeURL(ValueError):
    pass


def assert_public_url(url: str, resolver=socket.getaddrinfo) -> None:
    """Refuse non-http(s) URLs and hosts that resolve to private/loopback/link-local addresses."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise UnsafeURL("Only http(s) URLs can be fetched.")
    try:
        infos = resolver(p.hostname, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise UnsafeURL("Hostname could not be resolved.") from None
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise UnsafeURL("URL resolves to a non-public address.")


@dataclass
class FetchResult:
    status: int
    final_url: str
    text: str
    headers: dict
    ttfb_ms: int
    total_ms: int
    bytes: int
    truncated: bool = False
    redirects: list = field(default_factory=list)


def fetch(url: str, *, timeout: float, max_bytes: int, session: Optional[requests.Session] = None,
          check_url: Callable = assert_public_url, method: str = "GET", read_body: bool = True) -> FetchResult:
    s = session or requests.Session()
    current, hops = url, []
    start = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        check_url(current)
        r = s.request(method, current, timeout=timeout, allow_redirects=False, stream=True,
                      headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.5"})
        ttfb = int((time.monotonic() - start) * 1000)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location")
            r.close()
            if not loc:
                break
            hops.append(current)
            current = urljoin(current, loc)
            continue
        chunks, size, truncated = [], 0, False
        if read_body and method == "GET":
            for chunk in r.iter_content(8192):
                chunks.append(chunk)
                size += len(chunk)
                if size >= max_bytes:
                    truncated = True
                    break
        r.close()
        total = int((time.monotonic() - start) * 1000)
        ctype = r.headers.get("Content-Type", "")
        text = ""
        if chunks and ("html" in ctype.lower() or "text" in ctype.lower() or "xml" in ctype.lower() or not ctype):
            text = b"".join(chunks).decode(r.encoding or "utf-8", "replace")
        return FetchResult(r.status_code, current, text, dict(r.headers), ttfb, total, size, truncated, hops)
    raise UnsafeURL("Too many redirects.")


class RobotsChecker:
    """robots.txt per origin (cached). 4xx => allowed, 5xx/unreachable => disallowed (RFC 9309)."""

    def __init__(self, fetcher: Callable[[str], FetchResult], agent: str = "LeadFinderBot"):
        self._fetch, self.agent = fetcher, agent
        self._cache: dict = {}
        self.sitemaps: dict = {}
        self.found: dict = {}          # origin -> True if a robots.txt file exists

    def _load(self, origin: str) -> Optional[RobotFileParser]:
        if origin in self._cache:
            return self._cache[origin]
        rp: Optional[RobotFileParser] = RobotFileParser()
        try:
            res = self._fetch(origin + "/robots.txt")
            self.found[origin] = res.status == 200
            if res.status == 200:
                rp.parse(res.text.splitlines())
                self.sitemaps[origin] = list(rp.site_maps() or [])
            elif 400 <= res.status < 500:
                rp.parse([])                      # no robots.txt -> everything allowed
            else:
                rp = None                         # server error -> be conservative
        except (UnsafeURL, requests.RequestException):
            rp = None
        self._cache[origin] = rp
        return rp

    def allowed(self, url: str) -> bool:
        p = urlparse(url)
        rp = self._load(f"{p.scheme}://{p.netloc}")
        return False if rp is None else rp.can_fetch(self.agent, url)


# ------------------------------------------------------------------ HTML facts
SOCIAL_HOSTS = {"facebook.com": "facebook", "fb.com": "facebook", "instagram.com": "instagram", "linkedin.com": "linkedin",
                "twitter.com": "twitter", "x.com": "twitter", "youtube.com": "youtube", "tiktok.com": "tiktok"}
_SHARE_HINTS = ("sharer", "/share", "intent/", "/dialog/", "share.php", "/plugins/", "/tr?", "/sharing", "login", "/watch?", "/embed")
_EMAIL_TEXT = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_JUNK_EMAIL = re.compile(r"(\.(png|jpe?g|gif|svg|webp|css|js)$)|(^(you|your|name|email|user|example|test|john\.?doe)@)|"
                         r"(@(example|domain|email|yourdomain|sentry|wixpress|sentry-next\.wixpress)\.)|(@\d+x\.)", re.I)
_PHONE_TEXT = re.compile(r"(?<![\w/])(\+?\d[\d\s().\-]{7,17}\d)(?![\w/])")


def social_kind(url: str) -> Optional[str]:
    """Return the social network for a *profile-like* URL (not a share/login/embed link)."""
    try:
        p = urlparse(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    kind = next((k for d, k in SOCIAL_HOSTS.items() if host == d or host.endswith("." + d)), None)
    if not kind or any(h in url.lower() for h in _SHARE_HINTS):
        return None
    if len([x for x in p.path.split("/") if x]) < 1:
        return None
    return kind


def clean_emails(candidates) -> list:
    out = []
    for e in candidates:
        e = e.strip().strip(".,;:<>()[]").lower()
        if EMAIL_RE.match(e) and not _JUNK_EMAIL.search(e) and len(e) <= 120 and e not in out:
            out.append(e)
    return out


class HtmlFacts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = self.meta_description = self.og_description = self.lang = self.canonical = ""
        self.viewport = ""
        self.robots_meta = ""
        self.charset = False
        self.has_favicon = self.has_og = False
        self.og_tags = 0
        self.headings: list = []
        self.imgs = self.imgs_no_alt = 0
        self.inputs = self.inputs_unlabelled = 0
        self.links: list = []              # (href, text)
        self.links_no_name = self.buttons = self.buttons_no_name = 0
        self.tel_links: list = []
        self.mailto: list = []
        self.has_form = False
        self.ld_json = 0
        self.scripts = 0
        self.analytics = False
        self._text: list = []
        self._in = {"title": False, "script": False, "style": False}
        self._labels_for: set = set()
        self._label_depth = 0
        self._pending_inputs: list = []
        self._a: Optional[dict] = None
        self._btn: Optional[dict] = None

    # -- helpers
    @property
    def text(self) -> str:
        return " ".join(self._text)

    @property
    def word_count(self) -> int:
        return len(self.text.split())

    def feed_html(self, html: str) -> "HtmlFacts":
        try:
            self.feed(html)
            self.close()
        except Exception:  # malformed markup must not abort a run
            log.debug("HTML parse error", exc_info=True)
        self.inputs_unlabelled = sum(1 for i in self._pending_inputs if not (i["named"] or i["id"] in self._labels_for or i["in_label"]))
        self.inputs = len(self._pending_inputs)
        return self

    # -- parser callbacks
    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag in self._in:
            self._in[tag] = True
        if tag == "html":
            self.lang = a.get("lang", "").strip()
        elif tag == "meta":
            n, prop = a.get("name", "").lower(), a.get("property", "").lower()
            if n == "description":
                self.meta_description = a.get("content", "").strip()
            elif n == "viewport":
                self.viewport = a.get("content", "").strip().lower()
            elif n == "robots":
                self.robots_meta = a.get("content", "").lower()
            if prop == "og:description":
                self.og_description = a.get("content", "").strip()
            if prop.startswith("og:"):
                self.has_og, self.og_tags = True, self.og_tags + 1
            if "charset" in a or a.get("http-equiv", "").lower() == "content-type":
                self.charset = True
        elif tag == "link":
            rel = a.get("rel", "").lower()
            if "icon" in rel:
                self.has_favicon = True
            if "canonical" in rel:
                self.canonical = a.get("href", "")
        elif re.fullmatch(r"h[1-6]", tag):
            self.headings.append(int(tag[1]))
        elif tag == "img":
            self.imgs += 1
            if "alt" not in a or (not a["alt"].strip() and a.get("role") != "presentation"):
                self.imgs_no_alt += 1
            if self._a is not None and a.get("alt", "").strip():
                self._a["text"] += a["alt"]
        elif tag == "form":
            self.has_form = True
        elif tag == "label":
            self._label_depth += 1
            if a.get("for"):
                self._labels_for.add(a["for"])
        elif tag in ("input", "select", "textarea"):
            if a.get("type", "text").lower() not in ("hidden", "submit", "button", "image", "reset"):
                named = bool(a.get("aria-label") or a.get("aria-labelledby") or a.get("title"))
                self._pending_inputs.append({"id": a.get("id", "\0"), "named": named, "in_label": self._label_depth > 0})
        elif tag == "button":
            self.buttons += 1
            self._btn = {"text": a.get("aria-label", "") + a.get("title", "")}
        elif tag == "script":
            self.scripts += 1
            src = a.get("src", "")
            if "ld+json" in a.get("type", ""):
                self.ld_json += 1
            if any(x in src for x in ("googletagmanager", "google-analytics", "gtag", "plausible", "matomo")):
                self.analytics = True
        elif tag == "a":
            href = a.get("href", "").strip()
            self._a = {"href": href, "text": a.get("aria-label", "") + a.get("title", "")}
            if href.lower().startswith("tel:"):
                self.tel_links.append(href[4:].strip())
            elif href.lower().startswith("mailto:"):
                self.mailto.append(href[7:].split("?")[0])

    def handle_endtag(self, tag):
        if tag in self._in:
            self._in[tag] = False
        if tag == "label" and self._label_depth:
            self._label_depth -= 1
        elif tag == "a" and self._a is not None:
            if not self._a["text"].strip():
                self.links_no_name += 1
            self.links.append((self._a["href"], self._a["text"].strip()))
            self._a = None
        elif tag == "button" and self._btn is not None:
            if not self._btn["text"].strip():
                self.buttons_no_name += 1
            self._btn = None

    def handle_data(self, data):
        if self._in["title"]:
            self.title += data
        if self._in["script"] or self._in["style"]:
            return
        t = data.strip()
        if t:
            self._text.append(t)
            if self._a is not None:
                self._a["text"] += t
            if self._btn is not None:
                self._btn["text"] += t

    # -- derived
    def social_links(self) -> dict:
        found: dict = {}
        for href, _ in self.links:
            k = social_kind(href)
            if k and k not in found:
                found[k] = href.split("?")[0].rstrip("/") if "facebook.com/profile.php" not in href else href
        return found

    def emails(self) -> list:
        return clean_emails(list(self.mailto) + _EMAIL_TEXT.findall(self.text))

    def text_phones(self) -> list:
        return [m.strip() for m in _PHONE_TEXT.findall(self.text) if 9 <= sum(c.isdigit() for c in m) <= 15][:5]

    def internal_links(self, base: str) -> list:
        host = (urlparse(base).hostname or "").removeprefix("www.")
        out = []
        for href, text in self.links:
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "sms:", "whatsapp:")):
                continue
            absu = urljoin(base, href).split("#")[0]
            if urlparse(absu).scheme in ("http", "https") and absu not in [o[0] for o in out]:
                out.append((absu, text, (urlparse(absu).hostname or "").removeprefix("www.") == host))
        return out


def parse_html(html: str) -> HtmlFacts:
    return HtmlFacts().feed_html(html)
