"""Provider-agnostic discovery interface. Add a new source by subclassing DiscoveryProvider
and registering it in providers/__init__.py."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SearchParams:
    """Normalised search request handed to a provider."""
    category: str
    country: str = ""            # display name
    country_code: str = ""       # ISO 3166-1 alpha-2 (regionCode bias), optional
    region: str = ""
    city: str = ""
    custom_location: str = ""    # free text, e.g. "Oak Cliff, Dallas" or "-1.286,36.817"
    radius_m: Optional[int] = None
    center: Optional[tuple] = None   # (lat, lng) required for radius
    keywords: str = ""
    language: str = ""

    def location_text(self) -> str:
        parts = [self.custom_location] if self.custom_location else [self.city, self.region, self.country]
        return ", ".join(p.strip() for p in parts if p and p.strip())

    def text_query(self) -> str:
        what = " ".join(p for p in (self.category.strip(), self.keywords.strip()) if p)
        loc = self.location_text()
        return f"{what} in {loc}" if loc else what


@dataclass
class PlaceResult:
    provider: str
    place_id: str
    name: str
    address: str = ""
    phone: str = ""
    intl_phone: str = ""
    website: str = ""
    rating: Optional[float] = None
    review_count: int = 0
    maps_url: str = ""
    business_status: str = "OPERATIONAL"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    types: list = field(default_factory=list)
    address_parts: dict = field(default_factory=dict)  # city/region/country when provided
    emails: list = field(default_factory=list)         # public emails published by the provider's data
    description: str = ""
    socials: dict = field(default_factory=dict)        # kind -> url, only if the provider supplies them
    industry: str = ""                                 # provider-supplied category label
    source_label: str = ""                             # human-readable data source


@dataclass
class ProviderPage:
    places: list
    next_token: Optional[str] = None
    requests_used: int = 1


class DiscoveryProvider(ABC):
    name: str = ""
    label: str = ""
    supports_radius: bool = False
    supports_pagination: bool = True
    requires_key: bool = True
    terms_note: str = ""   # shown in the UI so users know the provider's usage rules

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    def search_page(self, params: SearchParams, page_token: Optional[str] = None) -> ProviderPage:
        """Fetch one page. Must raise ProviderError (retryable flag set) on failure."""

    def max_pages(self) -> int:
        return 3
