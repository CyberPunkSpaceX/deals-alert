from .base import Listing, SourceError
from .ebay import EbaySource
from .feeds import FeedsSource
from .serpapi import SerpApiSource

SOURCES = {s.key: s for s in (FeedsSource(), SerpApiSource(), EbaySource())}

__all__ = ["SOURCES", "Listing", "SourceError"]
