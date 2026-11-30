import os
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("SCHEDULER", "off")
    for k in ("APP_PASSWORD", "SERPAPI_KEY", "SMTP_HOST", "TWILIO_ACCOUNT_SID", "RESET_ADMIN_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    from app.sources import feeds

    feeds._cache.clear()
    db.init()
    yield


# ------------------------------------------------------------------ matching
from app.matching import extract_price, match, normalize  # noqa: E402

Q = "32 inch curved gaming monitor"


@pytest.mark.parametrize(
    "title,price,ok",
    [
        ('LG UltraGear 32" Curved QHD Gaming Monitor', 299.99, True),
        ("Samsung 32-inch curved gaming monitor", 380, True),
        ("AOC 32in curved gaming display", 249, True),  # synonym display
        ("MSI 27\" Curved Gaming Monitor", 179, False),  # wrong size
        ("LG 32\" curved gaming monitor", 449.99, False),  # too expensive
        ("LG 32\" flat gaming monitor", 249, False),  # not curved
        ("Gigabyte 320Hz curved gaming monitor", 249, False),  # 320 is not 32
    ],
)
def test_match_monitor(title, price, ok):
    assert match(title, price, Q, max_price=400).ok is ok


def test_exclude_and_min_price():
    assert not match("Monitor arm for 32 inch curved gaming monitors", 39.99, Q, exclude="arm", max_price=400).ok
    assert not match('LG 32" curved gaming monitor', 39.99, Q, max_price=400, min_price=100).ok


def test_match_modes():
    assert match("Curved gaming monitor 32\"", 1, "32 curved gaming monitor oled", mode="most").ok
    assert not match("Curved gaming monitor 32\"", 1, "32 curved gaming monitor oled", mode="all").ok
    assert match("random oled thing", 1, "32 curved oled", mode="any").ok


def test_phrase():
    assert match("Sony WH-1000XM5 headphones", 1, '"wh 1000xm5"').ok


@pytest.mark.parametrize(
    "text,price",
    [
        ("[Best Buy] LG 32\" - $299.99", 299.99),
        ("Thing CA$1,249.50 at Costco", 1249.50),
        ("£199 at Argos", 199.0),
        ("Monitor 1.299,99 €", 1299.99),
        ("no price here, 32 inch", None),
    ],
)
def test_extract_price(text, price):
    assert extract_price(text) == price


def test_normalize_inches():
    assert " 32 " in normalize('LG 32" thing')
    assert " 32 " in normalize("LG 32-inch thing")
    assert " 32 " in normalize("LG 32in thing")


# ------------------------------------------------------------------ sources
def test_parse_rfd_feed():
    from app.sources.feeds import parse_feed

    items = parse_feed("RFD", (FIX / "rfd.xml").read_bytes())
    assert len(items) == 6
    assert items[0].store == "Best Buy"
    assert items[0].price == 299.99
    assert items[4].price == 249.0


def test_parse_serpapi():
    from app.sources.serpapi import parse_results

    data = {"shopping_results": [
        {"title": "LG 32GN63T 32\" Curved", "product_link": "https://g.co/x", "extracted_price": 329.99, "source": "Best Buy", "thumbnail": "https://img"},
        {"title": "Broken", "price": "$10"},
    ]}
    out = parse_results(data, "CAD")
    assert len(out) == 1 and out[0].price == 329.99 and out[0].store == "Best Buy"


def test_parse_ebay():
    from app.sources.ebay import parse_results

    data = {"itemSummaries": [{"title": "Curved 32", "itemWebUrl": "https://ebay.ca/itm/1",
                               "price": {"value": "310.00", "currency": "CAD"}, "condition": "New"}]}
    out = parse_results(data)
    assert out[0].price == 310.0 and out[0].currency == "CAD" and "(New)" in out[0].title


# ------------------------------------------------------------------ engine
def _make_alert(**kw):
    from app import db

    a = dict(name="Monitor", query=Q, exclude_terms="refurbished, arm", max_price=400.0, min_price=None,
             country="CA", sources="feeds", match_mode="all", interval_minutes=60, notify_email="",
             notify_sms="", notify_ntfy="", enabled=1, created_at=db.now())
    a.update(kw)
    cols = ", ".join(a)
    return db.execute(f"INSERT INTO alerts({cols}) VALUES({', '.join(':' + k for k in a)})", a)


def _fake_feed(monkeypatch, path=FIX / "rfd.xml"):
    from app.sources import feeds

    monkeypatch.setattr(feeds, "fetch_feed", lambda name, url: feeds.parse_feed(name, path.read_bytes()))


def test_run_alert_end_to_end(monkeypatch):
    from app import db, engine

    _fake_feed(monkeypatch)
    sent = []
    monkeypatch.setattr(engine, "notify_alert", lambda alert, deals: sent.append(deals) or [])
    aid = _make_alert(notify_ntfy="my-topic")
    res = engine.run_alert(aid)
    assert res["matched"] == 2, res  # LG $299.99 and AOC $249
    assert res["new"] == 2 and res["notified"] == 2
    titles = " | ".join(d["title"] for d in sent[0])
    assert "AOC" in titles and "LG UltraGear" in titles and "Samsung" not in titles

    # second run: nothing new, nothing re-sent
    res2 = engine.run_alert(aid)
    assert res2["new"] == 0 and res2["notified"] == 0
    assert len(sent) == 1
    assert db.one("SELECT COUNT(*) c FROM deals")["c"] == 2


def test_price_drop_renotifies(monkeypatch, tmp_path):
    from app import engine

    _fake_feed(monkeypatch)
    sent = []
    monkeypatch.setattr(engine, "notify_alert", lambda alert, deals: sent.append(deals) or [])
    aid = _make_alert(notify_ntfy="t")
    engine.run_alert(aid)
    cheaper = tmp_path / "cheaper.xml"
    cheaper.write_text((FIX / "rfd.xml").read_text().replace("$299.99", "$259.99"))
    _fake_feed(monkeypatch, cheaper)
    from app.sources import feeds
    feeds._cache.clear()
    res = engine.run_alert(aid)
    assert res["notified"] == 1
    assert sent[-1][0]["price"] == 259.99


def test_source_error_is_recorded(monkeypatch):
    from app import db, engine
    from app.sources import feeds
    from app.sources.base import SourceError

    def boom(name, url):
        raise SourceError("RFD down")

    monkeypatch.setattr(feeds, "fetch_feed", boom)
    aid = _make_alert()
    res = engine.run_alert(aid)
    assert "RFD down" in res["errors"][0]
    assert "RFD down" in db.one("SELECT last_error FROM alerts WHERE id=?", (aid,))["last_error"]


def test_serpapi_respects_budget(monkeypatch):
    from app import db
    from app.sources.serpapi import SerpApiSource

    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setenv("SERPAPI_MONTHLY_BUDGET", "2")
    db.bump_usage("serpapi", 2)
    ok, status = SerpApiSource().available()
    assert not ok and "budget" in status


def test_backup(tmp_path):
    from app import scheduler

    for _ in range(3):
        _make_alert()
    path = scheduler.backup_now()
    assert path and path.exists() and path.stat().st_size > 0


def test_notify_message_format(monkeypatch):
    from app import notify

    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "deals@example.com")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t")
    monkeypatch.setenv("TWILIO_FROM", "+15550000000")
    calls = []
    monkeypatch.setattr(notify, "send_email", lambda to, s, t, h=None: calls.append(("email", to, s)))
    monkeypatch.setattr(notify, "send_sms", lambda to, b: calls.append(("sms", to, b)))
    alert = {"id": 1, "name": "Monitor", "query": Q, "notify_email": "a@x.com", "notify_sms": "+16135550000", "notify_ntfy": ""}
    deals = [{"title": "LG 32", "price": 299.99, "currency": "CAD", "url": "https://x/1", "store": "Best Buy"},
             {"title": "AOC 32", "price": 249.0, "currency": "CAD", "url": "https://x/2"}]
    assert notify.notify_alert(alert, deals) == []
    assert calls[0][0] == "email" and "from $249.00" in calls[0][2]
    assert calls[1][0] == "sms" and "AOC 32" in calls[1][2] and "+1 more" in calls[1][2]


# ------------------------------------------------------------------ web
@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.post("/login", data={"username": "admin", "password": "admin"})
        assert "Pick a real password" in r.text
        r = c.post("/account/password", data={"current": "admin", "new": "s3cret-pass", "confirm": "s3cret-pass"})
        assert "Password changed" in r.text
        yield c


@pytest.fixture
def anon():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def test_web_flow(client, monkeypatch):
    _fake_feed(monkeypatch)
    r = client.get("/")
    assert r.status_code == 200 and "No alerts yet" in r.text
    assert client.get("/alerts/new").status_code == 200
    r = client.post("/alerts", data={"query": Q, "max_price": "$400", "country": "CA", "sources": ["feeds"],
                                     "exclude_terms": "refurbished, arm", "match_mode": "all",
                                     "interval_minutes": "60", "enabled": "1"}, follow_redirects=False)
    assert r.status_code == 303
    loc = r.headers["location"].split("?")[0]
    import time

    for _ in range(50):  # creating an alert kicks off a background search
        r = client.get(loc)
        if "LG UltraGear" in r.text:
            break
        time.sleep(0.1)
    r = client.post(f"{loc}/run")
    assert r.status_code == 200 and "2 match, 0 new" in r.text
    assert "LG UltraGear" in r.text and "https://forums.redflagdeals.com/cc-aoc-5" in r.text
    assert client.get(f"{loc}/edit").status_code == 200
    assert "LG UltraGear" in client.get("/").text
    s = client.get("/settings")
    assert s.status_code == 200 and "RedFlagDeals" in s.text
    assert client.get("/api/alerts").json()[0]["max_price"] == 400.0
    r = client.post(f"{loc}/delete")
    assert "No alerts yet" in r.text


def test_login_required(anon):
    r = anon.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert anon.get("/api/alerts").status_code == 401
    assert anon.get("/healthz").status_code == 200
    assert "admin</code> / <code>admin" in anon.get("/login").text  # first-run hint


def test_default_login_forces_change(anon):
    r = anon.post("/login", data={"username": "admin", "password": "wrong"})
    assert "Wrong username or password" in r.text
    r = anon.post("/login", data={"username": "admin", "password": "admin"}, follow_redirects=False)
    assert r.headers["location"] == "/account/password"
    # every other page bounces back to the password form
    r = anon.get("/settings", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/account/password"
    assert anon.get("/api/alerts").status_code == 403
    # weak / mismatched choices are refused
    for new, confirm, err in [("admin", "admin", "at least 8"), ("abcdefgh", "abcdefgX", "match"),
                              ("password", "password", "first-try")]:
        r = anon.post("/account/password", data={"current": "admin", "new": new, "confirm": confirm})
        assert err in r.text, err
    r = anon.post("/account/password", data={"current": "nope", "new": "good-pass-1", "confirm": "good-pass-1"})
    assert "Current password is wrong" in r.text
    r = anon.post("/account/password", data={"current": "admin", "new": "good-pass-1", "confirm": "good-pass-1"})
    assert "Password changed" in r.text
    assert anon.get("/settings").status_code == 200
    # admin/admin no longer works and the hint is gone
    anon.post("/logout")
    assert "admin</code> / <code>admin" not in anon.get("/login").text
    assert "Wrong username" in anon.post("/login", data={"username": "admin", "password": "admin"}).text
    r = anon.post("/login", data={"username": "admin", "password": "good-pass-1"}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_old_sessions_die_on_password_change(client):
    from app import auth

    old_cookie = client.cookies.get(auth.COOKIE)
    assert auth.valid_session(old_cookie)
    auth.set_password("another-pass-2")
    assert not auth.valid_session(old_cookie)


def test_env_password_seeds_and_reset(monkeypatch):
    from app import auth, db

    monkeypatch.setenv("APP_PASSWORD", "from-env-123")
    auth.init()
    assert auth.check_login("admin", "from-env-123") and auth.must_change()
    auth.set_password("changed-456")
    auth.init()  # restart keeps the changed password
    assert auth.check_login("admin", "changed-456") and not auth.must_change()
    monkeypatch.delenv("APP_PASSWORD")
    monkeypatch.setenv("RESET_ADMIN_PASSWORD", "1")
    auth.init()
    assert auth.check_login("admin", "admin") and auth.must_change()


def test_lockout_after_many_failures(anon):
    for _ in range(10):
        anon.post("/login", data={"username": "admin", "password": "x"})
    r = anon.post("/login", data={"username": "admin", "password": "admin"})
    assert "Too many wrong guesses" in r.text
    from app import auth
    auth._failures.clear()
