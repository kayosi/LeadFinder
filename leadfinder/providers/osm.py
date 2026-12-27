"""OpenStreetMap discovery via Nominatim (geocoding the area) + Overpass (businesses with matching tags).

Data is crowd-sourced (ODbL, (c) OpenStreetMap contributors) and coverage varies a lot by region; phone, website
and email are often missing. This provider follows the public usage policies: it sends an identifying
User-Agent with a contact address (OSM_CONTACT_EMAIL is required), makes at most one request per second, issues
one geocode + one Overpass request per search and never bulk-downloads. Point it at your own Nominatim/Overpass
instances via OSM_NOMINATIM_URL / OSM_OVERPASS_URL for heavy use.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import requests

from ..errors import ProviderError, ProviderNotConfigured
from .base import DiscoveryProvider, PlaceResult, ProviderPage, SearchParams

log = logging.getLogger(__name__)

# category keyword -> list of (key, value) OSM tag filters.  Matched by substring on the lower-cased category.
CATEGORY_TAGS = {
    "plumber": [("craft", "plumber"), ("shop", "plumber")],
    "electrician": [("craft", "electrician")],
    "roofing": [("craft", "roofer")], "roofer": [("craft", "roofer")],
    "hvac": [("craft", "hvac")], "painter": [("craft", "painter")], "carpenter": [("craft", "carpenter")],
    "locksmith": [("shop", "locksmith"), ("craft", "locksmith")],
    "landscap": [("craft", "gardener")], "gardener": [("craft", "gardener")],
    "cleaning": [("shop", "dry_cleaning"), ("office", "cleaning")],
    "auto mechanic": [("shop", "car_repair")], "car repair": [("shop", "car_repair")], "mechanic": [("shop", "car_repair")],
    "car wash": [("amenity", "car_wash")], "tire": [("shop", "tyres")], "auto body": [("shop", "car_repair")],
    "barber": [("shop", "hairdresser")], "hair salon": [("shop", "hairdresser")], "hairdresser": [("shop", "hairdresser")],
    "nail": [("shop", "beauty")], "beauty": [("shop", "beauty")], "spa": [("leisure", "spa"), ("shop", "beauty")],
    "gym": [("leisure", "fitness_centre")], "yoga": [("sport", "yoga")],
    "restaurant": [("amenity", "restaurant")], "cafe": [("amenity", "cafe")], "bakery": [("shop", "bakery")],
    "bar": [("amenity", "bar"), ("amenity", "pub")], "hotel": [("tourism", "hotel")], "caterer": [("craft", "caterer")],
    "dentist": [("amenity", "dentist")], "doctor": [("amenity", "doctors")], "pharmacy": [("amenity", "pharmacy")],
    "veterinar": [("amenity", "veterinary")], "optician": [("shop", "optician")], "physio": [("healthcare", "physiotherapist")],
    "chiropract": [("healthcare", "chiropractor")],
    "accountant": [("office", "accountant")], "lawyer": [("office", "lawyer")], "real estate": [("office", "estate_agent")],
    "insurance": [("office", "insurance")], "photograph": [("craft", "photographer"), ("shop", "photo")],
    "architect": [("office", "architect")],
    "driving school": [("amenity", "driving_school")], "daycare": [("amenity", "kindergarten"), ("amenity", "childcare")],
    "tutor": [("amenity", "tutoring")], "music school": [("amenity", "music_school")],
    "supermarket": [("shop", "supermarket")], "clothing": [("shop", "clothes")], "florist": [("shop", "florist")],
}
SOCIAL_TAGS = {"contact:facebook": "facebook", "contact:instagram": "instagram", "contact:twitter": "twitter",
               "contact:youtube": "youtube", "contact:tiktok": "tiktok", "facebook": "facebook", "instagram": "instagram"}
MAX_RESULTS = 100


def tags_for(category: str) -> list:
    c = (category or "").lower()
    for key in sorted(CATEGORY_TAGS, key=len, reverse=True):
        if key in c:
            return CATEGORY_TAGS[key]
    return []


class OpenStreetMapProvider(DiscoveryProvider):
    name = "osm"
    label = "OpenStreetMap (Overpass)"
    supports_radius = True
    supports_pagination = False
    requires_key = False
    terms_note = ("Open data (ODbL, © OpenStreetMap contributors). Coverage and completeness vary. "
                  "Throttled to 1 request/second per the public usage policy; requires OSM_CONTACT_EMAIL.")

    def __init__(self, contact: str = "", *, nominatim_url="https://nominatim.openstreetmap.org",
                 overpass_url="https://overpass-api.de/api/interpreter", timeout: float = 30,
                 max_retries: int = 2, session: Optional[requests.Session] = None, sleep=time.sleep,
                 min_interval: float = 1.0):
        self.contact = contact.strip()
        self.nominatim_url, self.overpass_url = nominatim_url.rstrip("/"), overpass_url
        self.timeout, self.max_retries, self.min_interval = timeout, max_retries, min_interval
        self._session = session or requests.Session()
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last = 0.0

    def is_configured(self) -> bool:
        return bool(self.contact)

    def max_pages(self) -> int:
        return 1

    @property
    def _headers(self) -> dict:
        return {"User-Agent": f"LeadFinder/2 (+{self.contact})", "Accept": "application/json"}

    def _throttle(self) -> None:
        with self._lock:
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()

    def _request(self, method: str, url: str, **kw):
        last = "unknown error"
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                r = self._session.request(method, url, headers=self._headers, timeout=self.timeout, **kw)
            except (requests.Timeout, requests.ConnectionError) as e:
                last = f"network error: {type(e).__name__}"
            else:
                if r.status_code == 200:
                    try:
                        return r.json()
                    except ValueError:
                        raise ProviderError("OpenStreetMap returned invalid JSON.") from None
                last = f"HTTP {r.status_code}"
                if r.status_code not in (429, 502, 503, 504):
                    raise ProviderError(f"OpenStreetMap request failed ({last}).", code="provider_rejected")
            if attempt < self.max_retries:
                self._sleep(min(5 * (attempt + 1), 20))
        raise ProviderError(f"OpenStreetMap unavailable after retries ({last}).", retryable=True, code="provider_unavailable")

    def search_page(self, params: SearchParams, page_token: Optional[str] = None) -> ProviderPage:
        if not self.contact:
            raise ProviderNotConfigured("Set OSM_CONTACT_EMAIL (required by the OpenStreetMap usage policy).")
        filters = tags_for(params.category)
        if not filters:
            raise ProviderError(f"The OpenStreetMap provider has no tag mapping for category '{params.category}'. "
                                "Try a more common category (e.g. plumber, dentist, restaurant, hair salon).",
                                code="provider_rejected")
        requests_used = 0
        if params.center and params.radius_m:
            area = f"(around:{int(params.radius_m)},{params.center[0]},{params.center[1]})"
        else:
            q = params.location_text()
            if not q:
                raise ProviderError("OpenStreetMap needs a location (city/region/country) or a centre point with radius.",
                                    code="provider_rejected")
            geo = self._request("GET", f"{self.nominatim_url}/search",
                                params={"q": q, "format": "json", "limit": 1, **({"countrycodes": params.country_code.lower()} if params.country_code else {})})
            requests_used += 1
            if not geo:
                raise ProviderError(f"OpenStreetMap could not find the location '{q}'.", code="provider_rejected")
            s, n, w, e = (float(x) for x in geo[0]["boundingbox"])
            area = f"({s},{w},{n},{e})"
        kw = f'["name"~"{_escape(params.keywords)}",i]' if params.keywords else '["name"]'
        parts = "".join(f'nwr["{k}"="{v}"]{kw}{area};' for k, v in filters)
        query = f"[out:json][timeout:25];({parts});out center tags {MAX_RESULTS};"
        data = self._request("POST", self.overpass_url, data={"data": query})
        requests_used += 1
        places = [self._parse(el) for el in data.get("elements", []) if el.get("tags", {}).get("name")]
        return ProviderPage(places=places, next_token=None, requests_used=requests_used)

    def _parse(self, el: dict) -> PlaceResult:
        t = el["tags"]
        center = el.get("center") or {}
        lat, lon = el.get("lat", center.get("lat")), el.get("lon", center.get("lon"))
        street = " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x)
        addr = ", ".join(x for x in (street, t.get("addr:suburb"), t.get("addr:city"), t.get("addr:postcode"), t.get("addr:country")) if x)
        phone = t.get("phone") or t.get("contact:phone") or ""
        email = t.get("email") or t.get("contact:email") or ""
        website = t.get("website") or t.get("contact:website") or ""
        socials = {kind: _social_url(kind, t[tag]) for tag, kind in SOCIAL_TAGS.items() if t.get(tag)}
        kind_tag = next((f"{k}={t[k]}" for k in ("shop", "amenity", "craft", "office", "healthcare", "leisure", "tourism") if k in t), "")
        osm_id = f"{el['type']}/{el['id']}"
        status = "CLOSED_PERMANENTLY" if any(k.startswith(("disused:", "abandoned:")) for k in t) else "OPERATIONAL"
        return PlaceResult(
            provider=self.name, place_id=osm_id, name=t["name"], address=addr, phone=phone.split(";")[0].strip(),
            intl_phone=phone.split(";")[0].strip() if phone.strip().startswith("+") else "", website=website,
            maps_url=f"https://www.openstreetmap.org/{osm_id}", business_status=status, latitude=lat, longitude=lon,
            types=[kind_tag] if kind_tag else [], emails=[email.split(";")[0].strip()] if email else [],
            description=t.get("description", ""), socials={k: v for k, v in socials.items() if v},
            industry=kind_tag.split("=")[-1].replace("_", " ") if kind_tag else "", source_label="OpenStreetMap",
            address_parts={"city": t.get("addr:city", ""), "country": t.get("addr:country", "")})


def _escape(s: str) -> str:
    return "".join(c for c in s if c.isalnum() or c in " -'").replace('"', "")


def _social_url(kind: str, value: str) -> str:
    v = value.strip()
    if v.startswith(("http://", "https://")):
        return v
    base = {"facebook": "https://www.facebook.com/", "instagram": "https://www.instagram.com/",
            "twitter": "https://twitter.com/", "youtube": "https://www.youtube.com/", "tiktok": "https://www.tiktok.com/@"}[kind]
    return base + v.lstrip("@/")
