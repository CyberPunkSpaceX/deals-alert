"""Google Shopping via SerpApi: searches every big retailer in a country at once.

Needs SERPAPI_KEY. The free plan is small, so the app keeps a monthly budget
(SERPAPI_MONTHLY_BUDGET) and refuses to blow past it.
"""
from __future__ import annotations

from typing import Any

from .. import db
from ..config import Country, settings
from .base import Listing, SourceError, http_client

ENDPOINT = "https://serpapi.com/search.json"


def parse_results(data: dict[str, Any], currency: str) -> list[Listing]:
    out: list[Listing] = []
    for item in data.get("shopping_results") or []:
        title = item.get("title")
        url = item.get("link") or item.get("product_link")
        if not title or not url:
            continue
        price = item.get("extracted_price")
        if price is None:
            from ..matching import extract_price

            price = extract_price(str(item.get("price") or ""))
        out.append(
            Listing(
                title=title,
                url=url,
                price=float(price) if price is not None else None,
                currency=currency,
                image=item.get("thumbnail"),
                store=item.get("source"),
                source="Google Shopping",
            )
        )
    return out


class SerpApiSource:
    key = "serpapi"
    label = "Google Shopping (SerpApi)"
    help = "Searches Best Buy, Amazon, Walmart, Newegg, Canada Computers and friends in one go. Needs a SerpApi key."

    def available(self) -> tuple[bool, str]:
        if not settings.serpapi_key:
            return False, "Not configured (set SERPAPI_KEY)"
        used = db.usage_this_month(self.key)
        budget = settings.serpapi_monthly_budget
        if used >= budget:
            return False, f"Monthly budget used up ({used}/{budget})"
        return True, f"Ready ({used}/{budget} searches used this month)"

    def search(self, alert: dict[str, Any], country: Country) -> list[Listing]:
        ok, status = self.available()
        if not ok:
            raise SourceError(status)
        params: dict[str, Any] = {
            "engine": "google_shopping",
            "q": alert["query"],
            "gl": country.google_gl,
            "hl": "en",
            "api_key": settings.serpapi_key,
            "num": 40,
        }
        if alert.get("max_price"):
            params["max_price"] = int(float(alert["max_price"]))
        if alert.get("min_price"):
            params["min_price"] = int(float(alert["min_price"]))
        try:
            with http_client(timeout=40) as client:
                resp = client.get(ENDPOINT, params=params)
            db.bump_usage(self.key)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise SourceError(f"SerpApi: {str(exc).replace(settings.serpapi_key, '***')}") from exc
        if data.get("error"):
            raise SourceError(f"SerpApi: {data['error']}")
        return parse_results(data, country.currency)
