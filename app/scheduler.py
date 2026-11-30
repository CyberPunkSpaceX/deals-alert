"""Background loop: runs due alerts and the nightly SQLite backup."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import db, engine
from .config import settings

log = logging.getLogger("deals.scheduler")
TICK_SECONDS = 60
_running: set[int] = set()


def due_alert_ids() -> list[int]:
    rows = db.query("SELECT id, interval_minutes, last_run_at FROM alerts WHERE enabled = 1")
    now = datetime.now(timezone.utc)
    due = []
    for r in rows:
        if not r["last_run_at"]:
            due.append(r["id"])
            continue
        last = datetime.fromisoformat(r["last_run_at"])
        if now - last >= timedelta(minutes=max(15, r["interval_minutes"])):
            due.append(r["id"])
    return due


async def run_in_background(alert_id: int, manual: bool = False) -> dict | None:
    if alert_id in _running:
        return None
    _running.add(alert_id)
    try:
        return await asyncio.to_thread(engine.run_alert, alert_id, True, manual)
    finally:
        _running.discard(alert_id)


def backup_now() -> Path | None:
    target = settings.backup_dir
    if not target:
        return None
    out_dir = Path(target)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = out_dir / f"deals-{stamp}.db"
    src = sqlite3.connect(settings.db_path)
    try:
        with sqlite3.connect(dest) as dst:
            src.backup(dst)
    finally:
        src.close()
    backups = sorted(out_dir.glob("deals-*.db"))
    for old in backups[: -settings.backup_keep]:
        old.unlink(missing_ok=True)
    db.set_meta("last_backup", f"{db.now()} {dest.name}")
    log.info("backup written to %s", dest)
    return dest


def _backup_due() -> bool:
    if not settings.backup_dir:
        return False
    now = datetime.now()
    if now.hour != settings.backup_hour:
        return False
    return db.get_meta("last_backup_day") != now.strftime("%Y-%m-%d")


async def loop() -> None:
    log.info("scheduler started (tick %ss)", TICK_SECONDS)
    while True:
        try:
            for alert_id in due_alert_ids():
                await run_in_background(alert_id)
            if _backup_due():
                await asyncio.to_thread(backup_now)
                db.set_meta("last_backup_day", datetime.now().strftime("%Y-%m-%d"))
        except Exception:  # noqa: BLE001
            log.exception("scheduler tick failed")
        await asyncio.sleep(TICK_SECONDS)
