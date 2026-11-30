from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ..config import Country, settings


@dataclass
class Listing:
    title: str
    url: str
    price: float | None = None
    currency: str | None = None
    image: str | None = None
    store: str | None = None
    source: str = ""


class SourceError(Exception):
    pass


class Source(Protocol):
    key: str
    label: str
    help: str

    def available(self) -> tuple[bool, str]:
        """(usable?, human-readable status)."""

    def search(self, alert: dict[str, Any], country: Country) -> list[Listing]:
        ...


def http_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": settings.user_agent, "Accept-Language": "en-CA,en;q=0.8"},
    )
