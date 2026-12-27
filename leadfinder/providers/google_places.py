"""Google Places API (New) - Text Search."""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import requests

from ..errors import ProviderError, ProviderNotConfigured
from .base import DiscoveryProvider, PlaceResult, ProviderPage, SearchParams

log = logging.getLogger(__name__)

API_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.addressComponents",
    "places.nationalPhoneNumber", "places.internationalPhoneNumber", "places.websiteUri",
    "places.rating", "places.userRatingCount", "places.googleMapsUri", "places.businessStatus",
    "places.location", "places.types", "nextPageToken",
])
RETRYABLE = {408, 429, 500, 502, 503, 504}


def _component(components: list, *kinds: str) -> str:
    for c in components or []:
        if any(k in c.get("types", []) for k in kinds):
            return c.get("longText") or c.get("shortText") or ""
    return ""


class GooglePlacesProvider(DiscoveryProvider):
    name = "google_places"
    label = "Google Places (New)"
    supports_radius = True
    terms_note = "Subject to the Google Maps Platform Terms of Service. Billed per request."

    def __init__(self, api_key: str, *, timeout: float = 30, max_retries: int = 4,
                 min_interval: float = 0.2, session: Optional[requests.Session] = None,
                 sleep=time.sleep):
        self._key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.min_interval = min_interval
        self._session = session or requests.Session()
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last_call = 0.0

    def is_configured(self) -> bool:
        return bool(self._key)

    # -- request plumbing ---------------------------------------------------
    def _throttle(self) -> None:
        with self._lock:
            wait = self._last_call + self.min_interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            self._last_call = time.monotonic()

    def _post(self, body: dict) -> dict:
        if not self._key:
            raise ProviderNotConfigured("GOOGLE_PLACES_API_KEY is not set.")
        headers = {"Content-Type": "application/json", "X-Goog-Api-Key": self._key,
                   "X-Goog-FieldMask": FIELD_MASK}
        last_err = "unknown error"
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                r = self._session.post(API_URL, json=body, headers=headers, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as e:
                last_err = f"network error: {type(e).__name__}"
                log.warning("Places request failed (attempt %d): %s", attempt + 1, last_err)
            else:
                if r.status_code == 200:
                    try:
                        return r.json()
                    except ValueError:
                        raise ProviderError("Google returned invalid JSON.", retryable=False) from None
                last_err = self._describe_error(r)
                if r.status_code not in RETRYABLE:
                    raise ProviderError(last_err, retryable=False, status=502 if r.status_code >= 500 else 400,
                                        code="provider_rejected")
                log.warning("Places HTTP %s (attempt %d)", r.status_code, attempt + 1)
                retry_after = r.headers.get("Retry-After") if hasattr(r, "headers") else None
                if retry_after and retry_after.isdigit():
                    self._sleep(min(int(retry_after), 60))
                    continue
            if attempt < self.max_retries:
                self._sleep(min(2 ** attempt, 30))
        raise ProviderError(f"Google Places failed after retries: {last_err}", retryable=True,
                            code="provider_unavailable")

    @staticmethod
    def _describe_error(r) -> str:
        msg = ""
        try:
            err = r.json().get("error", {})
            msg = err.get("message", "")
        except Exception:
            pass
        hint = {400: "Bad request", 401: "Invalid API key", 403: "Access denied (check the key and that Places API (New) is enabled / billing active)",
                429: "Rate limited"}.get(r.status_code, "")
        return f"Google API error {r.status_code}" + (f" ({hint})" if hint else "") + (f": {msg[:160]}" if msg else "")

    # -- public ---------------------------------------------------------------
    def build_body(self, params: SearchParams, page_token: Optional[str]) -> dict:
        body: dict = {"textQuery": params.text_query(), "pageSize": 20}
        if params.country_code:
            body["regionCode"] = params.country_code.upper()
        if params.language:
            body["languageCode"] = params.language
        if params.center and params.radius_m:
            body["locationBias"] = {"circle": {
                "center": {"latitude": params.center[0], "longitude": params.center[1]},
                "radius": float(min(params.radius_m, 50000))}}
        if page_token:
            body["pageToken"] = page_token
        return body

    def search_page(self, params: SearchParams, page_token: Optional[str] = None) -> ProviderPage:
        data = self._post(self.build_body(params, page_token))
        places = [self._parse(p) for p in data.get("places", []) if p.get("id")]
        return ProviderPage(places=places, next_token=data.get("nextPageToken"), requests_used=1)

    def _parse(self, p: dict) -> PlaceResult:
        comps = p.get("addressComponents", [])
        loc = p.get("location") or {}
        return PlaceResult(
            provider=self.name, place_id=p["id"], name=(p.get("displayName") or {}).get("text", ""),
            address=p.get("formattedAddress", ""), phone=p.get("nationalPhoneNumber", ""),
            intl_phone=p.get("internationalPhoneNumber", ""), website=p.get("websiteUri", ""),
            rating=p.get("rating"), review_count=int(p.get("userRatingCount") or 0),
            maps_url=p.get("googleMapsUri", ""), business_status=p.get("businessStatus", "OPERATIONAL"),
            latitude=loc.get("latitude"), longitude=loc.get("longitude"), types=p.get("types", []),
            source_label="Google Places", industry=(p.get("types") or [""])[0].replace("_", " "),
            address_parts={
                "city": _component(comps, "locality", "postal_town", "administrative_area_level_3", "sublocality"),
                "region": _component(comps, "administrative_area_level_1"),
                "country": _component(comps, "country"),
            })
