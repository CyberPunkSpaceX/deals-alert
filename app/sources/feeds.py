"""Deal-community RSS feeds (RedFlagDeals, Slickdeals, ...). Free, no key.

These feeds list *deals people posted*, so they catch real sales and price
errors, but only for products somebody bothered to post.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any

import feedparser

from .. import db
from ..config import BUILTIN_FEEDS, Country
from ..matching import extract_price
from .base import Listing, SourceError, http_client

_CACHE_TTL = 600  # seconds; several alerts share one download
_cache: dict[str, tuple[float, list[Listing]]] = {}
_lock = threading.Lock()


def feeds_for(country_code: str) -> list[tuple[str, str]]:
    feeds = list(BUILTIN_FEEDS.get(country_code, []))
    disabled = {r["url"] for r in db.query("SELECT url FROM feeds WHERE enabled = 0")}
    feeds = [f for f in feeds if f[1] not in disabled]
    for row in db.query(
        "SELECT name, url FROM feeds WHERE country = ? AND enabled = 1", (country_code,)
    ):
        if row["url"] not in {u for _, u in feeds}:
            feeds.append((row["name"], row["url"]))
    return feeds


_STORE_RE = re.compile(r"^\s*\[([^\]]{1,40})\]\s*")
_AT_STORE_RE = re.compile(r"\s(?:at|@)\s+([A-Z][\w.&' -]{1,30})\s*$")


def parse_feed(name: str, content: bytes | str) -> list[Listing]:
    parsed = feedparser.parse(content)
    out: list[Listing] = []
    for entry in parsed.entries:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        if not title or not link:
            continue
        store = None
        m = _STORE_RE.match(title)
        if m:
            store = m.group(1).strip()
        else:
            m = _AT_STORE_RE.search(title)
            if m:
                store = m.group(1).strip()
        price = extract_price(title)
        if price is None:
            summary = re.sub(r"<[^>]+>", " ", entry.get("summary") or "")
            price = extract_price(summary[:400])
        image = None
        for media in entry.get("media_thumbnail") or entry.get("media_content") or []:
            if media.get("url"):
                image = media["url"]
                break
        out.append(Listing(title=title, url=link, price=price, image=image, store=store, source=name))
    return out


def fetch_feed(name: str, url: str) -> list[Listing]:
    with _lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return hit[1]
    try:
        with http_client() as client:
            resp = client.get(url)
            resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"{name}: {exc}") from exc
    items = parse_feed(name, resp.content)
    with _lock:
        _cache[url] = (time.time(), items)
    return items


class FeedsSource:
    key = "feeds"
    label = "Deal forums (RSS)"
    help = "RedFlagDeals in Canada, Slickdeals in the US, and more. Free, no key."

    def available(self) -> tuple[bool, str]:
        return True, "Ready (no key needed)"

    def search(self, alert: dict[str, Any], country: Country) -> list[Listing]:
        feeds = feeds_for(country.code)
        if not feeds:
            raise SourceError(f"No deal feeds configured for {country.name}. Add one in Settings.")
        results: list[Listing] = []
        errors: list[str] = []
        for name, url in feeds:
            try:
                for item in fetch_feed(name, url):
                    item.currency = item.currency or country.currency
                    results.append(item)
            except SourceError as exc:
                errors.append(str(exc))
        if errors and not results:
            raise SourceError("; ".join(errors))
        return results
