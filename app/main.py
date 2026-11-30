from __future__ import annotations

import asyncio
import base64
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, notify, scheduler
from .config import BUILTIN_FEEDS, COUNTRIES, settings
from .sources import SOURCES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))
VERSION = "1.0.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    task = asyncio.create_task(scheduler.loop()) if settings.scheduler_enabled else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Deals Alert", version=VERSION, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    password = settings.app_password
    if not password or request.url.path in ("/healthz",):
        return await call_next(request)
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
        except Exception:  # noqa: BLE001
            user, pw = "", ""
        if secrets.compare_digest(user, settings.app_user) and secrets.compare_digest(pw, password):
            return await call_next(request)
    return Response("Login required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Deals Alert"'})


def redirect(url: str, msg: str | None = None) -> RedirectResponse:
    if msg:
        url += ("&" if "?" in url else "?") + "msg=" + quote(msg)
    return RedirectResponse(url, status_code=303)


def render(request: Request, name: str, **ctx: Any) -> HTMLResponse:
    ctx.setdefault("msg", request.query_params.get("msg"))
    ctx["countries"] = COUNTRIES
    ctx["sources"] = SOURCES
    ctx["version"] = VERSION
    return templates.TemplateResponse(request, name, ctx)


def _num(value: str | None) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return round(float(str(value).replace("$", "").replace(",", "").strip()), 2)
    except ValueError:
        raise HTTPException(400, f"Not a number: {value}")


# ---------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    alerts = db.query(
        """SELECT a.*,
                  (SELECT COUNT(*) FROM deals d WHERE d.alert_id = a.id AND d.dismissed = 0) AS deal_count,
                  (SELECT MIN(price) FROM deals d WHERE d.alert_id = a.id AND d.dismissed = 0) AS best_price
           FROM alerts a ORDER BY a.enabled DESC, a.name"""
    )
    recent = db.query(
        """SELECT d.*, a.name AS alert_name FROM deals d JOIN alerts a ON a.id = d.alert_id
           WHERE d.dismissed = 0 ORDER BY d.first_seen DESC, d.price ASC LIMIT 30"""
    )
    return render(request, "index.html", alerts=alerts, recent=recent)


def _blank_alert() -> dict[str, Any]:
    return {
        "id": None, "name": "", "query": "", "exclude_terms": "", "max_price": None, "min_price": None,
        "country": settings.default_country, "sources": "feeds" + (",serpapi" if settings.serpapi_key else ""),
        "match_mode": "all", "interval_minutes": 60, "notify_email": "", "notify_sms": "", "notify_ntfy": "",
        "enabled": 1,
    }


@app.get("/alerts/new", response_class=HTMLResponse)
def new_alert(request: Request):
    return render(request, "alert_form.html", alert=_blank_alert(), channels=notify.channel_status())


def _alert_from_form(form: dict[str, Any]) -> dict[str, Any]:
    query = (form.get("query") or "").strip()
    if not query:
        raise HTTPException(400, "Search words are required")
    country = (form.get("country") or settings.default_country).upper()
    if country not in COUNTRIES:
        raise HTTPException(400, "Unknown country")
    sources = [s for s in form.get("sources", []) if s in SOURCES] or ["feeds"]
    mode = form.get("match_mode") if form.get("match_mode") in ("all", "most", "any") else "all"
    try:
        interval = max(15, int(form.get("interval_minutes") or 60))
    except ValueError:
        interval = 60
    return {
        "name": (form.get("name") or "").strip() or query[:60],
        "query": query,
        "exclude_terms": (form.get("exclude_terms") or "").strip(),
        "max_price": _num(form.get("max_price")),
        "min_price": _num(form.get("min_price")),
        "country": country,
        "sources": ",".join(sources),
        "match_mode": mode,
        "interval_minutes": interval,
        "notify_email": (form.get("notify_email") or "").strip(),
        "notify_sms": (form.get("notify_sms") or "").strip(),
        "notify_ntfy": (form.get("notify_ntfy") or "").strip(),
        "enabled": 1 if form.get("enabled", "1") in ("1", "on", "true") else 0,
    }


async def _form(request: Request) -> dict[str, Any]:
    raw = await request.form()
    data: dict[str, Any] = {k: v for k, v in raw.items()}
    data["sources"] = raw.getlist("sources")
    if "enabled" not in raw:
        data["enabled"] = "0"
    return data


@app.post("/alerts")
async def create_alert(request: Request):
    a = _alert_from_form(await _form(request))
    a["created_at"] = db.now()
    cols = ", ".join(a)
    marks = ", ".join(f":{k}" for k in a)
    alert_id = db.execute(f"INSERT INTO alerts({cols}) VALUES({marks})", a)
    asyncio.create_task(scheduler.run_in_background(alert_id, manual=True))
    return redirect(f"/alerts/{alert_id}", "Alert saved. First search is running; refresh in a few seconds.")


@app.get("/alerts/{alert_id}", response_class=HTMLResponse)
def alert_detail(request: Request, alert_id: int, show: str = "active"):
    alert = db.one("SELECT * FROM alerts WHERE id = ?", (alert_id,))
    if not alert:
        raise HTTPException(404)
    where = "" if show == "all" else "AND dismissed = 0"
    deals = db.query(
        f"SELECT * FROM deals WHERE alert_id = ? {where} ORDER BY price IS NULL, price ASC, first_seen DESC",
        (alert_id,),
    )
    runs = db.query("SELECT * FROM runs WHERE alert_id = ? ORDER BY id DESC LIMIT 10", (alert_id,))
    return render(
        request, "alert.html", alert=alert, deals=deals, runs=runs, show=show,
        running=alert_id in scheduler._running,
    )


@app.get("/alerts/{alert_id}/edit", response_class=HTMLResponse)
def edit_alert(request: Request, alert_id: int):
    alert = db.one("SELECT * FROM alerts WHERE id = ?", (alert_id,))
    if not alert:
        raise HTTPException(404)
    return render(request, "alert_form.html", alert=dict(alert), channels=notify.channel_status())


@app.post("/alerts/{alert_id}")
async def update_alert(request: Request, alert_id: int):
    a = _alert_from_form(await _form(request))
    sets = ", ".join(f"{k} = :{k}" for k in a)
    db.execute(f"UPDATE alerts SET {sets} WHERE id = :id", {**a, "id": alert_id})
    return redirect(f"/alerts/{alert_id}", "Alert updated.")


@app.post("/alerts/{alert_id}/delete")
def delete_alert(alert_id: int):
    db.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))
    return redirect("/", "Alert deleted. It had a good run.")


@app.post("/alerts/{alert_id}/toggle")
def toggle_alert(alert_id: int):
    db.execute("UPDATE alerts SET enabled = 1 - enabled WHERE id = ?", (alert_id,))
    return redirect(f"/alerts/{alert_id}")


@app.post("/alerts/{alert_id}/run")
async def run_alert_now(alert_id: int):
    if alert_id in scheduler._running:
        return redirect(f"/alerts/{alert_id}", "Already searching, hold your horses.")
    result = await scheduler.run_in_background(alert_id, manual=True)
    if not result:
        return redirect(f"/alerts/{alert_id}")
    msg = f"Scanned {result['scanned']} listings, {result['matched']} match, {result['new']} new"
    if result["notified"]:
        msg += f", notified about {result['notified']}"
    if result["errors"]:
        msg += ". Problems: " + "; ".join(result["errors"])
    return redirect(f"/alerts/{alert_id}", msg)


@app.post("/deals/{deal_id}/dismiss")
def dismiss_deal(deal_id: int):
    row = db.one("SELECT alert_id, dismissed FROM deals WHERE id = ?", (deal_id,))
    if not row:
        raise HTTPException(404)
    db.execute("UPDATE deals SET dismissed = 1 - dismissed WHERE id = ?", (deal_id,))
    return redirect(f"/alerts/{row['alert_id']}")


# ---------------------------------------------------------------- settings
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    custom = db.query("SELECT * FROM feeds ORDER BY country, name")
    builtin_disabled = {r["url"] for r in custom if not r["enabled"]}
    return render(
        request, "settings.html",
        source_status={k: s.available() for k, s in SOURCES.items()},
        channels=notify.channel_status(),
        builtin=BUILTIN_FEEDS,
        builtin_disabled=builtin_disabled,
        custom=[r for r in custom if r["url"] not in {u for fl in BUILTIN_FEEDS.values() for _, u in fl}],
        last_backup=db.get_meta("last_backup"),
        backup_dir=settings.backup_dir,
        public_url=settings.public_url,
    )


@app.post("/settings/feeds")
def add_feed(country: str = Form(...), name: str = Form(...), url: str = Form(...)):
    if not url.startswith(("http://", "https://")):
        return redirect("/settings", "Feed URL must start with http:// or https://")
    db.execute(
        "INSERT INTO feeds(country, name, url, enabled) VALUES(?,?,?,1) "
        "ON CONFLICT(url) DO UPDATE SET enabled = 1, name = excluded.name, country = excluded.country",
        (country.upper(), name.strip(), url.strip()),
    )
    return redirect("/settings", "Feed added.")


@app.post("/settings/feeds/toggle")
def toggle_feed(url: str = Form(...), country: str = Form("CA"), name: str = Form("")):
    row = db.one("SELECT * FROM feeds WHERE url = ?", (url,))
    if row:
        db.execute("UPDATE feeds SET enabled = 1 - enabled WHERE url = ?", (url,))
    else:  # built-in feed being switched off for the first time
        db.execute("INSERT INTO feeds(country, name, url, enabled) VALUES(?,?,?,0)", (country, name, url))
    return redirect("/settings")


@app.post("/settings/feeds/delete")
def delete_feed(url: str = Form(...)):
    db.execute("DELETE FROM feeds WHERE url = ?", (url,))
    return redirect("/settings", "Feed removed.")


@app.post("/settings/test-notify")
def test_notify(channel: str = Form(...), target: str = Form(...)):
    target = target.strip()
    try:
        if channel == "email":
            notify.send_email(target, "Deals Alert test", "If you can read this, email alerts work. Your wallet is now in danger.")
        elif channel == "sms":
            notify.send_sms(target, "Deals Alert test: SMS works. Your wallet is now in danger.")
        elif channel == "ntfy":
            notify.send_ntfy(target, "Deals Alert test", "Push works. Your wallet is now in danger.")
        else:
            return redirect("/settings", "Unknown channel")
    except notify.NotifyError as exc:
        return redirect("/settings", str(exc))
    return redirect("/settings", f"Test {channel} sent to {target}.")


@app.post("/settings/backup")
async def backup(request: Request):
    path = await asyncio.to_thread(scheduler.backup_now)
    return redirect("/settings", f"Backup written: {path.name}" if path else "BACKUP_DIR is not set.")


# ---------------------------------------------------------------- api
@app.get("/healthz")
def healthz():
    db.one("SELECT 1")
    return {"status": "ok", "version": VERSION}


@app.get("/api/alerts")
def api_alerts():
    return JSONResponse([dict(r) for r in db.query("SELECT * FROM alerts ORDER BY id")])


@app.get("/api/alerts/{alert_id}/deals")
def api_deals(alert_id: int):
    return JSONResponse(
        [dict(r) for r in db.query("SELECT * FROM deals WHERE alert_id = ? AND dismissed = 0 ORDER BY price", (alert_id,))]
    )
