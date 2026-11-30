"""Runtime configuration.

Every secret can be given as VAR or VAR_FILE (Docker secrets style). The _FILE
form wins, so secrets never have to sit in the stack file in plain text.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def env(name: str, default: str = "") -> str:
    file_path = os.environ.get(f"{name}_FILE")
    if file_path:
        try:
            return Path(file_path).read_text(encoding="utf-8").strip()
        except OSError:
            return default
    return os.environ.get(name, default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    currency: str
    google_gl: str
    ebay_marketplace: str | None


COUNTRIES: dict[str, Country] = {
    c.code: c
    for c in [
        Country("CA", "Canada", "CAD", "ca", "EBAY_CA"),
        Country("US", "United States", "USD", "us", "EBAY_US"),
        Country("GB", "United Kingdom", "GBP", "uk", "EBAY_GB"),
        Country("AU", "Australia", "AUD", "au", "EBAY_AU"),
        Country("DE", "Germany", "EUR", "de", "EBAY_DE"),
        Country("FR", "France", "EUR", "fr", "EBAY_FR"),
        Country("IE", "Ireland", "EUR", "ie", "EBAY_IE"),
        Country("NZ", "New Zealand", "NZD", "nz", None),
    ]
}

# Free, key-less deal feeds per country. Users can add more in Settings.
BUILTIN_FEEDS: dict[str, list[tuple[str, str]]] = {
    "CA": [("RedFlagDeals Hot Deals", "https://forums.redflagdeals.com/feed/forum/9")],
    "US": [
        (
            "Slickdeals Frontpage",
            "https://slickdeals.net/newsearch.php?mode=frontpage&searcharea=deals&searchin=first&rss=1",
        )
    ],
    "GB": [("hotukdeals Hot", "https://www.hotukdeals.com/rss/hot")],
    "AU": [("OzBargain", "https://www.ozbargain.com.au/deals/feed")],
    "DE": [("mydealz Hot", "https://www.mydealz.de/rss/hot")],
    "FR": [("Dealabs Hot", "https://www.dealabs.com/rss/hot")],
}


class Settings:
    """Read lazily so tests can tweak os.environ."""

    @property
    def data_dir(self) -> Path:
        return Path(env("DATA_DIR", "/data"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "deals.db"

    @property
    def backup_dir(self) -> str:
        return env("BACKUP_DIR", "")

    @property
    def backup_keep(self) -> int:
        return env_int("BACKUP_KEEP", 14)

    @property
    def backup_hour(self) -> int:
        return env_int("BACKUP_HOUR", 3)

    @property
    def public_url(self) -> str:
        return env("PUBLIC_URL", "http://localhost:8089").rstrip("/")

    @property
    def app_user(self) -> str:
        return env("APP_USER", "admin")

    @property
    def app_password(self) -> str:
        return env("APP_PASSWORD", "")

    @property
    def reset_admin_password(self) -> bool:
        return env("RESET_ADMIN_PASSWORD", "").lower() in ("1", "true", "yes", "on")

    @property
    def default_country(self) -> str:
        return env("DEFAULT_COUNTRY", "CA").upper()

    @property
    def scheduler_enabled(self) -> bool:
        return env("SCHEDULER", "on").lower() not in ("0", "off", "false", "no")

    @property
    def user_agent(self) -> str:
        return env("USER_AGENT", "Mozilla/5.0 (X11; Linux x86_64) DealsAlert/1.0")

    # --- sources ---
    @property
    def serpapi_key(self) -> str:
        return env("SERPAPI_KEY")

    @property
    def serpapi_monthly_budget(self) -> int:
        return env_int("SERPAPI_MONTHLY_BUDGET", 240)

    @property
    def serpapi_min_hours(self) -> int:
        return env_int("SERPAPI_MIN_HOURS", 12)

    @property
    def ebay_client_id(self) -> str:
        return env("EBAY_CLIENT_ID")

    @property
    def ebay_client_secret(self) -> str:
        return env("EBAY_CLIENT_SECRET")

    # --- notifications ---
    @property
    def smtp_host(self) -> str:
        return env("SMTP_HOST")

    @property
    def smtp_port(self) -> int:
        return env_int("SMTP_PORT", 587)

    @property
    def smtp_user(self) -> str:
        return env("SMTP_USER")

    @property
    def smtp_password(self) -> str:
        return env("SMTP_PASSWORD")

    @property
    def smtp_from(self) -> str:
        return env("SMTP_FROM") or self.smtp_user

    @property
    def smtp_security(self) -> str:
        # starttls (587), ssl (465) or none
        return env("SMTP_SECURITY", "starttls").lower()

    @property
    def twilio_sid(self) -> str:
        return env("TWILIO_ACCOUNT_SID")

    @property
    def twilio_token(self) -> str:
        return env("TWILIO_AUTH_TOKEN")

    @property
    def twilio_from(self) -> str:
        return env("TWILIO_FROM")

    @property
    def ntfy_server(self) -> str:
        return env("NTFY_SERVER", "https://ntfy.sh").rstrip("/")

    @property
    def ntfy_token(self) -> str:
        return env("NTFY_TOKEN")


settings = Settings()
