"""Email (SMTP), SMS (Twilio) and push (ntfy) notifications."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from html import escape
from typing import Any

import httpx

from .config import settings


class NotifyError(Exception):
    pass


def channel_status() -> dict[str, tuple[bool, str]]:
    return {
        "email": (
            bool(settings.smtp_host and settings.smtp_from),
            f"SMTP {settings.smtp_host}:{settings.smtp_port}" if settings.smtp_host else "Not configured (set SMTP_HOST, SMTP_USER, SMTP_PASSWORD)",
        ),
        "sms": (
            bool(settings.twilio_sid and settings.twilio_token and settings.twilio_from),
            f"Twilio from {settings.twilio_from}" if settings.twilio_sid else "Not configured (set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM)",
        ),
        "ntfy": (True, f"ntfy via {settings.ntfy_server} (free phone push)"),
    }


def _fmt_price(deal: dict[str, Any]) -> str:
    if deal.get("price") is None:
        return "price ?"
    return f"${deal['price']:,.2f} {deal.get('currency') or ''}".strip()


def send_email(to: str, subject: str, text: str, html: str | None = None) -> None:
    ok, status = channel_status()["email"]
    if not ok:
        raise NotifyError(status)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        if settings.smtp_security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
            if settings.smtp_security == "starttls":
                server.starttls(context=ssl.create_default_context())
        with server:
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        raise NotifyError(f"Email failed: {exc}") from exc


def send_sms(to: str, body: str) -> None:
    ok, status = channel_status()["sms"]
    if not ok:
        raise NotifyError(status)
    url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_sid}/Messages.json"
    try:
        resp = httpx.post(
            url,
            auth=(settings.twilio_sid, settings.twilio_token),
            data={"To": to, "From": settings.twilio_from, "Body": body[:1500]},
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        raise NotifyError(f"SMS failed: {exc}") from exc
    if resp.status_code >= 300:
        raise NotifyError(f"SMS failed: HTTP {resp.status_code} {resp.text[:200]}")


def send_ntfy(topic: str, title: str, body: str, click: str | None = None) -> None:
    headers = {"Title": title.encode("ascii", "replace").decode(), "Tags": "moneybag"}
    if click:
        headers["Click"] = click
    if settings.ntfy_token:
        headers["Authorization"] = f"Bearer {settings.ntfy_token}"
    try:
        resp = httpx.post(f"{settings.ntfy_server}/{topic}", content=body.encode(), headers=headers, timeout=30)
    except Exception as exc:  # noqa: BLE001
        raise NotifyError(f"ntfy failed: {exc}") from exc
    if resp.status_code >= 300:
        raise NotifyError(f"ntfy failed: HTTP {resp.status_code}")


def notify_alert(alert: dict[str, Any], deals: list[dict[str, Any]]) -> list[str]:
    """Send one bundled message per channel. Returns a list of error strings."""
    if not deals:
        return []
    deals = sorted(deals, key=lambda d: (d.get("price") is None, d.get("price") or 0))
    alert_url = f"{settings.public_url}/alerts/{alert['id']}"
    n = len(deals)
    best = deals[0]
    subject = f"Deal alert: {alert['name']} - {n} match{'es' if n != 1 else ''}, from {_fmt_price(best)}"
    lines = [f"{_fmt_price(d)}  {d['title']}\n  {d['url']}" for d in deals[:15]]
    text = f"{subject}\n\n" + "\n\n".join(lines) + f"\n\nAll matches: {alert_url}\n"
    rows = "".join(
        f"<tr><td style='padding:4px 10px;white-space:nowrap'><b>{escape(_fmt_price(d))}</b></td>"
        f"<td style='padding:4px 10px'><a href='{escape(d['url'])}'>{escape(d['title'])}</a>"
        f"<br><small>{escape(d.get('store') or d.get('source') or '')}</small></td></tr>"
        for d in deals[:15]
    )
    html = (
        f"<h2>{escape(alert['name'])}</h2><p>{n} new match{'es' if n != 1 else ''} "
        f"for <i>{escape(alert['query'])}</i>.</p><table>{rows}</table>"
        f"<p><a href='{escape(alert_url)}'>Open in Deals Alert</a></p>"
    )
    errors: list[str] = []
    for to in [e.strip() for e in (alert.get("notify_email") or "").split(",") if e.strip()]:
        try:
            send_email(to, subject, text, html)
        except NotifyError as exc:
            errors.append(str(exc))
    sms_body = f"Deal: {best['title'][:90]} {_fmt_price(best)} {best['url']}"
    if n > 1:
        sms_body += f" (+{n - 1} more: {alert_url})"
    for to in [p.strip() for p in (alert.get("notify_sms") or "").split(",") if p.strip()]:
        try:
            send_sms(to, sms_body)
        except NotifyError as exc:
            errors.append(str(exc))
    topic = (alert.get("notify_ntfy") or "").strip()
    if topic:
        try:
            send_ntfy(topic, subject, "\n".join(f"{_fmt_price(d)} {d['title']}" for d in deals[:8]), best["url"])
        except NotifyError as exc:
            errors.append(str(exc))
    return errors
