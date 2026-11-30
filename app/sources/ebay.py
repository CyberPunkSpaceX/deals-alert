"""eBay Browse API. Free developer keys; per-country marketplaces."""
from __future__ import annotations

import base64
import threading
import time
from typing import Any

from ..config import Country, settings
from .base import Listing, SourceError, http_client

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"

_token: tuple[float, str] | None = None
_lock = threading.Lock()


def _get_token() -> str:
    global _token
    with _lock:
        if _token and _token[0] > time.time() + 60:
            return _token[1]
        creds = f"{settings.ebay_client_id}:{settings.ebay_client_secret}".encode()
        with http_client() as client:
            resp = client.post(
                TOKEN_URL,
                headers={
                    "Authorization": "Basic " + base64.b64encode(creds).decode(),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "grant_type": "client_credentials",
                    "scope": "https://api.ebay.com/oauth/api_scope",
                },
            )
        if resp.status_code != 200:
            raise SourceError(f"eBay login failed (HTTP {resp.status_code})")
        body = resp.json()
        _token = (time.time() + int(body.get("expires_in", 7200)), body["access_token"])
        return _token[1]


def parse_results(data: dict[str, Any]) -> list[Listing]:
    out: list[Listing] = []
    for item in data.get("itemSummaries") or []:
        price = item.get("price") or {}
        try:
            value = float(price.get("value")) if price.get("value") is not None else None
        except (TypeError, ValueError):
            value = None
        title = item.get("title")
        url = item.get("itemWebUrl")
        if not title or not url:
            continue
        condition = item.get("condition")
        out.append(
            Listing(
                title=f"{title} ({condition})" if condition else title,
                url=url,
                price=value,
                currency=price.get("currency"),
                image=(item.get("image") or {}).get("imageUrl"),
                store=(item.get("seller") or {}).get("username", "eBay"),
                source="eBay",
            )
        )
    return out


class EbaySource:
    key = "ebay"
    label = "eBay"
    help = "eBay listings for the chosen country. Needs free eBay developer keys."

    def available(self) -> tuple[bool, str]:
        if not (settings.ebay_client_id and settings.ebay_client_secret):
            return False, "Not configured (set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET)"
        return True, "Ready"

    def search(self, alert: dict[str, Any], country: Country) -> list[Listing]:
        ok, status = self.available()
        if not ok:
            raise SourceError(status)
        if not country.ebay_marketplace:
            raise SourceError(f"eBay has no marketplace for {country.name}")
        filters = [f"priceCurrency:{country.currency}", "buyingOptions:{FIXED_PRICE}"]
        lo = alert.get("min_price") or ""
        hi = alert.get("max_price") or ""
        if lo or hi:
            filters.append(f"price:[{lo}..{hi}]")
        filters.append(f"deliveryCountry:{country.code}")
        try:
            token = _get_token()
            with http_client() as client:
                resp = client.get(
                    SEARCH_URL,
                    params={"q": alert["query"], "limit": 50, "filter": ",".join(filters)},
                    headers={
                        "Authorization": f"Bearer {token}",
                        "X-EBAY-C-MARKETPLACE-ID": country.ebay_marketplace,
                    },
                )
            resp.raise_for_status()
        except SourceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise SourceError(f"eBay: {exc}") from exc
        return parse_results(resp.json())
