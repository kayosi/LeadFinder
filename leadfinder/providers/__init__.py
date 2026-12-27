from __future__ import annotations

from typing import Callable, Dict

from ..config import Config
from ..errors import ValidationError
from .base import DiscoveryProvider, PlaceResult, ProviderPage, SearchParams
from .google_places import GooglePlacesProvider
from .osm import OpenStreetMapProvider

__all__ = ["DiscoveryProvider", "PlaceResult", "ProviderPage", "SearchParams", "ProviderRegistry"]


class ProviderRegistry:
    """Maps provider names to factories so new sources can be plugged in (or faked in tests)."""

    def __init__(self, config: Config):
        self._factories: Dict[str, Callable[[], DiscoveryProvider]] = {}
        self._cache: Dict[str, DiscoveryProvider] = {}
        self.register("google_places", lambda: GooglePlacesProvider(
            config.google_api_key, timeout=config.google_timeout, max_retries=config.google_max_retries,
            min_interval=config.google_min_interval))
        self.register("osm", lambda: OpenStreetMapProvider(
            config.osm_contact_email, nominatim_url=config.osm_nominatim_url, overpass_url=config.osm_overpass_url,
            timeout=config.google_timeout))

    def register(self, name: str, factory: Callable[[], DiscoveryProvider]) -> None:
        self._factories[name] = factory
        self._cache.pop(name, None)

    def get(self, name: str) -> DiscoveryProvider:
        if name not in self._factories:
            raise ValidationError(f"Unknown provider '{name}'.")
        if name not in self._cache:
            self._cache[name] = self._factories[name]()
        return self._cache[name]

    def describe(self) -> list:
        out = []
        for n in self._factories:
            p = self.get(n)
            out.append({"name": p.name, "label": p.label, "configured": p.is_configured(),
                        "supports_radius": p.supports_radius, "supports_pagination": p.supports_pagination,
                        "requires_key": p.requires_key, "terms_note": p.terms_note})
        return out
