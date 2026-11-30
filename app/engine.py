"""Run an alert: ask every source, filter, store, notify."""
from __future__ import annotations

import logging
import time
from typing import Any

from . import db
from .config import COUNTRIES, settings
from .matching import match
from .notify import notify_alert
from .sources import SOURCES, Listing, SourceError

log = logging.getLogger("deals.engine")

# Re-notify for a deal we already told you about only if it got this much cheaper.
PRICE_DROP_RATIO = 0.97


def get_alert(alert_id: int) -> dict[str, Any] | None:
    return db.row_to_dict(db.one("SELECT * FROM alerts WHERE id = ?", (alert_id,)))


def filter_listings(alert: dict[str, Any], listings: list[Listing]) -> list[Listing]:
    out = []
    seen = set()
    for item in listings:
        if item.url in seen:
            continue
        res = match(
            item.title,
            item.price,
            alert["query"],
            alert.get("exclude_terms") or "",
            alert.get("max_price"),
            alert.get("min_price"),
            alert.get("match_mode") or "all",
        )
        if res.ok:
            seen.add(item.url)
            out.append(item)
    return out


def store(alert_id: int, items: list[Listing]) -> tuple[int, list[dict[str, Any]]]:
    """Upsert matches. Returns (#new, deals that deserve a notification)."""
    ts = db.now()
    new = 0
    to_notify: list[dict[str, Any]] = []
    with db.tx() as c:
        for it in items:
            row = c.execute(
                "SELECT * FROM deals WHERE alert_id = ? AND url = ?", (alert_id, it.url)
            ).fetchone()
            if row is None:
                c.execute(
                    "INSERT INTO deals(alert_id, source, title, price, currency, url, image, store, first_seen, last_seen)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (alert_id, it.source, it.title, it.price, it.currency, it.url, it.image, it.store, ts, ts),
                )
                new += 1
                deal = dict(id=c.execute("SELECT last_insert_rowid()").fetchone()[0], **it.__dict__)
                to_notify.append(deal)
            else:
                c.execute(
                    "UPDATE deals SET title=?, price=?, image=COALESCE(?, image), last_seen=? WHERE id=?",
                    (it.title, it.price, it.image, ts, row["id"]),
                )
                old = row["notified_price"]
                if (
                    not row["dismissed"]
                    and it.price is not None
                    and old is not None
                    and it.price <= old * PRICE_DROP_RATIO
                ):
                    to_notify.append(dict(id=row["id"], **it.__dict__))
    return new, to_notify


def run_alert(alert_id: int, notify: bool = True, manual: bool = False) -> dict[str, Any]:
    alert = get_alert(alert_id)
    if alert is None:
        return {"error": "alert not found"}
    country = COUNTRIES.get(alert["country"]) or COUNTRIES[settings.default_country]
    listings: list[Listing] = []
    errors: list[str] = []
    wanted = [s for s in (alert["sources"] or "feeds").split(",") if s in SOURCES]
    for key in wanted:
        src = SOURCES[key]
        if key == "serpapi" and not manual and not _serpapi_due(alert_id):
            continue  # paid searches run at most every SERPAPI_MIN_HOURS
        ok, status = src.available()
        if not ok and status.startswith("Not configured"):
            continue  # ticked but no key yet: skip quietly, Settings shows why
        try:
            listings.extend(src.search(alert, country))
            if key == "serpapi":
                db.set_meta(f"serpapi_last:{alert_id}", str(time.time()))
        except SourceError as exc:
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("source %s crashed", key)
            errors.append(f"{src.label}: unexpected error {exc}")

    matches = filter_listings(alert, listings)
    new, to_notify = store(alert_id, matches)

    notified = 0
    channels = _channel_count(alert)
    if notify and to_notify and channels:
        n_errors = notify_alert(alert, to_notify)
        errors.extend(n_errors)
        if len(n_errors) < channels:  # at least one channel got through
            ts = db.now()
            with db.tx() as c:
                for d in to_notify:
                    c.execute(
                        "UPDATE deals SET notified_price = ?, notified_at = ? WHERE id = ?",
                        (d.get("price"), ts, d["id"]),
                    )
            notified = len(to_notify)

    message = "; ".join(errors) if errors else None
    db.execute(
        "UPDATE alerts SET last_run_at = ?, last_error = ? WHERE id = ?",
        (db.now(), message, alert_id),
    )
    db.execute(
        "INSERT INTO runs(alert_id, started_at, found, new, notified, message) VALUES(?,?,?,?,?,?)",
        (alert_id, db.now(), len(matches), new, notified, message),
    )
    db.execute(
        "DELETE FROM runs WHERE alert_id = ? AND id NOT IN "
        "(SELECT id FROM runs WHERE alert_id = ? ORDER BY id DESC LIMIT 50)",
        (alert_id, alert_id),
    )
    log.info("alert %s: %d scanned, %d matched, %d new, %d notified", alert_id, len(listings), len(matches), new, notified)
    return {"scanned": len(listings), "matched": len(matches), "new": new, "notified": notified, "errors": errors}


def _channel_count(alert: dict[str, Any]) -> int:
    n = len([e for e in (alert.get("notify_email") or "").split(",") if e.strip()])
    n += len([p for p in (alert.get("notify_sms") or "").split(",") if p.strip()])
    n += 1 if (alert.get("notify_ntfy") or "").strip() else 0
    return n


def _serpapi_due(alert_id: int) -> bool:
    last = float(db.get_meta(f"serpapi_last:{alert_id}", "0") or 0)
    return time.time() - last >= settings.serpapi_min_hours * 3600
