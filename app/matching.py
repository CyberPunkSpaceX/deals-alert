"""Decide whether a listing matches an alert.

The goal: "32 inch curved gaming monitor" should match
'LG 32" UltraGear Curved Gaming Monitor - $349' but not
'27-inch curved gaming monitor' or 'monitor arm for 32 inch screens' (if the
user excluded "arm").
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Words that carry no meaning for matching.
STOPWORDS = {
    "a", "an", "the", "for", "and", "or", "with", "of", "in", "on", "to",
    "inch", "inches", "in.", "deal", "deals", "new", "sale", "price",
}

# Tiny synonym table: any word on the right counts as the word on the left.
SYNONYMS: dict[str, set[str]] = {
    "monitor": {"monitor", "display", "screen"},
    "tv": {"tv", "television"},
    "laptop": {"laptop", "notebook"},
    "headphones": {"headphones", "headphone", "headset", "earbuds"},
    "ssd": {"ssd", "nvme", "solid"},
}

_PRICE_RE = re.compile(
    r"(?:(?:CA|C|US|AU|NZ|A)?\$|£|€|USD|CAD|GBP|EUR)\s?(\d{1,3}(?:[,\s]\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"|(\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?)\s?€",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    text = text.lower()
    # 32" / 32” / 32'' / 32-inch / 32in  ->  "32 "
    text = re.sub(r"(\d+(?:\.\d+)?)\s*(?:\"|”|″|''|-?\s?inch(?:es)?\b|-?in\b)", r"\1 ", text)
    text = re.sub(r"[^a-z0-9.$]+", " ", text)
    return f" {text.strip()} "


def tokenize(text: str) -> list[str]:
    return [t for t in normalize(text).split() if t and t not in STOPWORDS]


def parse_terms(raw: str) -> list[str]:
    """Split user input on commas or spaces; keep "quoted phrases" whole."""
    phrases = re.findall(r'"([^"]+)"', raw)
    rest = re.sub(r'"[^"]+"', " ", raw)
    words = [w for w in re.split(r"[,\s]+", rest) if w]
    return [p.lower().strip() for p in phrases] + [w.lower() for w in words]


def _contains(haystack: str, term: str) -> bool:
    term_norm = normalize(term).strip()
    if not term_norm:
        return True
    if " " in term_norm:  # phrase
        return f" {term_norm} " in haystack
    options = SYNONYMS.get(term_norm, {term_norm})
    for opt in options:
        # allow simple plurals: monitor -> monitors
        if re.search(rf"\s{re.escape(opt)}(?:s|es)?\s", haystack):
            return True
    return False


def extract_price(text: str) -> float | None:
    """Pull the first sensible price out of free text like a deal title."""
    for m in _PRICE_RE.finditer(text):
        raw = m.group(1) or m.group(2)
        if m.group(2):  # European 1.299,99 €
            raw = raw.replace(".", "").replace(" ", "").replace(",", ".")
        else:
            raw = raw.replace(",", "").replace(" ", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        if value > 0:
            return value
    return None


@dataclass
class MatchResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def match(
    title: str,
    price: float | None,
    query: str,
    exclude: str = "",
    max_price: float | None = None,
    min_price: float | None = None,
    mode: str = "all",
) -> MatchResult:
    hay = normalize(title)
    reasons: list[str] = []

    terms = [t for t in parse_terms(query) if t not in STOPWORDS]
    if terms:
        hits = [t for t in terms if _contains(hay, t)]
        if mode == "any":
            need = 1
        elif mode == "most":
            need = max(1, -(-len(terms) * 3 // 4))  # ceil(75%)
        else:
            need = len(terms)
        if len(hits) < need:
            missing = [t for t in terms if t not in hits]
            reasons.append("missing: " + ", ".join(missing))

    for bad in parse_terms(exclude):
        if _contains(hay, bad):
            reasons.append(f"excluded word: {bad}")

    if max_price is not None or min_price is not None:
        if price is None:
            reasons.append("no price found")
        else:
            if max_price is not None and price > max_price:
                reasons.append(f"price {price:.2f} > {max_price:.2f}")
            if min_price is not None and price < min_price:
                reasons.append(f"price {price:.2f} < {min_price:.2f}")

    return MatchResult(ok=not reasons, reasons=reasons)
