# Copyright (c) 2026 Faryaan Khan
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
import datetime as dt
import os
import tempfile

os.environ["DODOFARE_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("DATABASE_URL", None)
os.environ["ADMIN_TOKEN"] = "test-admin"
os.environ["CACHE_SECONDS"] = "0"
os.environ["AUTO_REFRESH"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, ingest  # noqa: E402
from app.main import app  # noqa: E402
from app.sources import rates, travelpayouts  # noqa: E402

TODAY = dt.date.today()
PLACES = {"KUL": ("Kuala Lumpur", "Malaysia", 3.1, 101.7), "SIN": ("Singapore", "Singapore", 1.35, 103.99),
          "CDG": ("Paris", "France", 49.0, 2.55), "LHR": ("London", "United Kingdom", 51.47, -0.45)}


def fake_fetch(origin, dest, month, client=None):
    """Stand-in for the Travelpayouts API: one cheap fare on the 20th of each month."""
    y, m = map(int, month.split("-"))
    return [{"depart": dt.date(y, m, 20), "price": 42.0, "carrier": "AK", "flight_number": "700",
             "transfers": 0, "link": "https://www.aviasales.com/search/x"}]


def fake_autocomplete(term, locale="en", client=None):
    out = []
    for code, (city, country, lat, lon) in PLACES.items():
        if term.upper() == code or term.lower() in city.lower():
            out.append({"code": code, "type": "city", "name": city, "city": city, "country": country,
                        "country_code": None, "lat": lat, "lon": lon})
    return out


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests never call real external APIs."""
    monkeypatch.setattr(travelpayouts, "autocomplete", fake_autocomplete)
    monkeypatch.setattr(travelpayouts, "fetch_month", fake_fetch)


def test_end_to_end():
    with TestClient(app) as c:
        assert c.get("/api/health").json()["ok"]
        assert len(c.get("/api/routes").json()) >= 5
        assert c.get("/api/status").json()["live"] is False

        depart = (TODAY + dt.timedelta(days=60)).isoformat()
        f = c.get(f"/api/forecast/KUL-SIN?depart={depart}").json()
        assert f["action"] in {"BUY", "WAIT"} and f["expected_low"] > 0
        assert isinstance(c.get("/api/deals").json(), list)
        # an unknown route with no data (and no live API key) gives a clear 404, bad input a 400
        assert c.get("/api/forecast/XXX-YYY?depart=" + depart).status_code == 404
        assert c.get("/api/forecast/not-a-route?depart=" + depart).status_code == 400
        assert len(c.get("/api/history/KUL-SIN").json()) > 50
        from app import __version__
        assert c.get("/api/health").json()["version"] == __version__


def test_live_ingest_and_endpoints():
    with TestClient(app) as c:
        saved = ingest.fetch_live(fetcher=fake_fetch)
        assert sum(saved.values()) > 0
        # running again the same day replaces the snapshot instead of duplicating it
        again = ingest.fetch_live(fetcher=fake_fetch)
        assert again == saved

        st = c.get("/api/status").json()
        assert st["live"] and st["last_updated"]
        lv = c.get("/api/live/KUL-SIN").json()
        assert lv["live"] and lv["fares"] and lv["fares"][0]["price"] == 42.0
        # a 42 fare on long-haul routes is far below the model's expectation -> a real deal
        deals = c.get("/api/deals").json()
        assert deals and all(d["source"] == "travelpayouts" for d in deals)

        # history is calibrated to the real price level: no cliff between demo and live weeks
        h = c.get("/api/history/KUL-LHR").json()
        older = sorted(x["avg"] for x in h[:-2])
        assert 0.5 < h[-1]["avg"] / older[len(older) // 2] < 2

        ingest.retrain()
        assert c.post("/api/admin/reload-model", headers={"X-Admin-Token": "test-admin"}).json()["changed"]


def test_alerts_double_opt_in_no_spam_and_unsubscribe(monkeypatch):
    from app import notify, security
    sent = []
    monkeypatch.setattr(notify, "email_enabled", lambda: True)
    monkeypatch.setattr(notify, "send_email", lambda to, subject, *a, **k: sent.append((to, subject)) or True)
    nxt = (TODAY.replace(day=1) + dt.timedelta(days=32)).replace(day=20)
    admin = {"X-Admin-Token": "test-admin"}
    with TestClient(app) as c:
        ingest.fetch_route_month("KUL-SIN", nxt.strftime("%Y-%m"), fetcher=fake_fetch)   # live fare: 42 USD
        w = c.post("/api/watches", json={"route": "KUL-SIN", "depart": nxt.isoformat(), "target_price": 9999,
                                         "email": "Someone@Example.com"}).json()
        assert w["token"] and w["email_confirmation_sent"]
        assert sent[-1][0] == "someone@example.com" and "Confirm" in sent[-1][1]
        # watches are private: no token, no list; emails are never returned
        assert c.get("/api/watches").json() == []
        mine = c.get(f"/api/watches?tokens={w['token']}").json()["watches"][0]
        assert mine["has_email"] and not mine["email_verified"] and "email" not in mine
        # tokens are stored hashed
        with db.connect() as conn:
            stored = conn.execute(db.watches.select().where(db.watches.c.id == w["id"])).first().token
        assert stored == security.hash_token(w["token"])

        # no alert before the address is confirmed
        assert c.post("/api/watches/check").status_code == 403
        assert not c.post("/api/watches/check", headers=admin).json()
        # forged confirm link is rejected; the real one works
        assert c.get(f"/api/watches/confirm?w={w['id']}&s=bad").status_code == 400
        assert c.get(f"/api/watches/confirm?w={w['id']}&s={security.sign('confirm', w['id'])}").status_code == 200

        fired = c.post("/api/watches/check", headers=admin).json()
        assert [x["watch_id"] for x in fired] == [w["id"]] and fired[0]["kind"] == "target"
        assert "$42" in sent[-1][1]
        # no spam: the same watch isn't alerted again (cooldown + needs a further price fall)
        assert not c.post("/api/watches/check", headers=admin).json()
        assert c.get(f"/api/watches?tokens={w['token']}").json()["alerts"]

        # a second alert for a confirmed address needs no new confirmation email
        before = len(sent)
        w2 = c.post("/api/watches", json={"route": "KUL-SIN", "depart": nxt.isoformat(), "modes": ["lowest"],
                                          "email": "someone@example.com"}).json()
        # ...just a short "alert set" receipt instead
        assert not w2["email_confirmation_sent"] and w2["email_already_confirmed"]
        assert len(sent) == before + 1 and sent[-1][1].startswith("Alert set")

        # bad input is rejected
        assert c.post("/api/watches", json={"route": "KUL-SIN", "depart": nxt.isoformat(), "email": "not-an-email"}).status_code == 422
        assert c.post("/api/watches", json={"route": "KUL-SIN", "depart": nxt.isoformat()}).status_code == 400

        # unsubscribe link (from the email) removes the alert; forged links don't
        assert c.get(f"/api/watches/unsubscribe?w={w['id']}&s=nope").status_code == 400
        assert c.get(f"/api/watches/unsubscribe?w={w['id']}&s={security.sign('unsub', w['id'])}").status_code == 200
        assert c.get(f"/api/watches?tokens={w['token']}").json()["watches"] == []
        assert c.delete(f"/api/watches/{w2['token']}").status_code == 204


RATES = {"USD": 1.0, "MYR": 4.0, "EUR": 0.9}


def test_alert_in_users_currency_end_to_end(monkeypatch):
    """RM1000 stays RM1000: stored in ringgit, compared in ringgit, and the email says RM."""
    from app import alerts, notify, security
    monkeypatch.setattr(alerts, "rates", lambda: RATES)
    sent = []
    monkeypatch.setattr(notify, "email_enabled", lambda: True)
    monkeypatch.setattr(notify, "send_email", lambda to, subject, text, *a, **k: sent.append((to, subject, text)) or True)
    nxt = (TODAY.replace(day=1) + dt.timedelta(days=32)).replace(day=20)
    with TestClient(app) as c:
        ingest.fetch_route_month("KUL-BKK", nxt.strftime("%Y-%m"), fetcher=fake_fetch)   # 42 USD = RM168
        w = c.post("/api/watches", json={"route": "KUL-BKK", "depart": nxt.isoformat(), "currency": "MYR",
                                         "target": 1000, "modes": ["target"], "email": "rm@example.com"}).json()
        assert w["currency"] == "MYR" and w["target"] == 1000 and w["target_display"] == "RM1,000"
        assert "RM1,000" in sent[-1][2]                                  # the confirmation email shows RM
        mine = c.get(f"/api/watches?tokens={w['token']}").json()["watches"][0]
        assert mine["target_display"] == "RM1,000"                      # not "243 USD"
        c.get(f"/api/watches/confirm?w={w['id']}&s={security.sign('confirm', w['id'])}")
        from app.main import model
        fired = ingest.check_watches(model())
        assert [f["kind"] for f in fired if f["watch_id"] == w["id"]] == ["target"]
        assert "RM168" in sent[-1][1] and "RM1,000" in sent[-1][2] and "Manage my alerts" in sent[-1][2]
        assert c.post("/api/watches", json={"route": "KUL-BKK", "depart": nxt.isoformat(), "currency": "XYZ",
                                            "target": 5, "email": "rm@example.com"}).status_code == 400


def test_alert_types_rules():
    """Each alert type, and the anti-spam rules applied per type."""
    from app import alerts
    today, now = TODAY, dt.datetime(2030, 1, 10, 12)
    adv_wait = {"action": "WAIT", "best_buy_date": (TODAY + dt.timedelta(days=9)).isoformat(), "expected_low": 80}
    adv_buy = {"action": "BUY", "best_buy_date": TODAY.isoformat(), "expected_low": 100}
    base = {"id": 1, "route": "KUL-SIN", "currency": "MYR", "target_local": None, "target_price": None,
            "alert_count": 0, "last_alert_at": None, "last_alert_price": None, "baseline_price": 100.0,
            "best_time_sent": False, "last_weekly_at": None, "created": now - dt.timedelta(days=1)}

    def ev(w, price, adv=adv_wait):
        return alerts.evaluate({**base, **w}, price, adv, today, now, RATES)

    # target in the user's currency: RM400 target; 99 USD = RM396 -> fires, 101 USD = RM404 -> doesn't
    assert ev({"modes": "target", "target_local": 400}, 99) == ("target", False)
    assert ev({"modes": "target", "target_local": 400}, 101) == (None, False)
    # lowest so far: needs a >= 5% fall below the starting price, then below the last alert
    assert ev({"modes": "lowest"}, 96) == (None, False)
    assert ev({"modes": "lowest"}, 95) == ("lowest", False)
    assert ev({"modes": "lowest", "last_alert_price": 95.0}, 92) == (None, False)
    # best time to buy: only when the model says today is the best day, and only once
    assert ev({"modes": "best_time"}, 100, adv_wait) == (None, False)
    assert ev({"modes": "best_time"}, 100, adv_buy) == ("best_time", False)
    assert ev({"modes": "best_time", "best_time_sent": True}, 100, adv_buy) == (None, False)
    # weekly: due 7 days after creation / last summary; independent of the event cooldown
    assert ev({"modes": "weekly"}, 100) == (None, False)
    assert ev({"modes": "weekly", "created": now - dt.timedelta(days=8)}, 100) == (None, True)
    assert ev({"modes": "weekly", "last_weekly_at": now - dt.timedelta(days=2),
               "created": now - dt.timedelta(days=30)}, 100) == (None, False)
    # anti-spam: 24 h cooldown and 8-per-watch cap block event alerts (but not the weekly summary)
    assert ev({"modes": "target,weekly", "target_local": 400, "last_alert_at": now - dt.timedelta(hours=3),
               "created": now - dt.timedelta(days=9)}, 50) == (None, True)
    assert ev({"modes": "target", "target_local": 400, "alert_count": 8}, 50) == (None, False)
    assert alerts.fmt(1000, "MYR") == "RM1,000" and alerts.fmt(243.4, "USD") == "$243" and alerts.fmt(900, "AED") == "AED 900"


def test_manage_alerts_magic_link(monkeypatch):
    from app import alerts, notify
    monkeypatch.setattr(alerts, "rates", lambda: RATES)
    links, sent = [], []
    monkeypatch.setattr(notify, "email_enabled", lambda: True)
    monkeypatch.setattr(notify, "send_email", lambda to, subject, text, *a, **k: sent.append((to, subject, text)) or True)
    real_send = alerts.send_manage_link
    monkeypatch.setattr(alerts, "send_manage_link", lambda email: links.append(email) or real_send(email))
    depart = (TODAY + dt.timedelta(days=50)).isoformat()
    with TestClient(app) as c:
        w = c.post("/api/watches", json={"route": "KUL-SIN", "depart": depart, "currency": "MYR", "target": 300,
                                         "modes": ["target", "weekly"], "email": "owner@example.com"}).json()
        other = c.post("/api/watches", json={"route": "KUL-SIN", "depart": depart, "modes": ["lowest"],
                                             "email": "someone-else@example.com"}).json()
        # same answer whether or not the address has alerts (no account enumeration)
        r1 = c.post("/api/manage/request", json={"email": "owner@example.com"}).json()
        r2 = c.post("/api/manage/request", json={"email": "nobody@example.com"}).json()
        assert r1 == r2 and links == ["owner@example.com"]
        token = sent[-1][2].split("/manage#t=")[1].split()[0]
        hdr = {"X-Manage-Token": token}
        assert c.get("/api/manage").status_code == 401
        assert c.get("/api/manage", headers={"X-Manage-Token": "x" * 40}).status_code == 401
        data = c.get("/api/manage", headers=hdr).json()
        assert [x["id"] for x in data["watches"]] == [w["id"]] and data["email"].startswith("o•••@")
        assert data["watches"][0]["target_display"] == "RM300" and data["watches"][0]["email_verified"]
        # edit: pause, change currency (target converts: RM300 = 75 USD = EUR 67.5), change types
        e = c.patch(f"/api/manage/watches/{w['id']}", json={"paused": True, "currency": "EUR"}, headers=hdr).json()
        assert e["paused"] and e["currency"] == "EUR" and round(e["target"], 1) == 67.5
        e = c.patch(f"/api/manage/watches/{w['id']}", json={"modes": ["lowest", "weekly"], "clear_target": True}, headers=hdr).json()
        assert e["modes"] == ["lowest", "weekly"] and e["target"] is None
        assert c.patch(f"/api/manage/watches/{w['id']}", json={"modes": ["target"]}, headers=hdr).status_code == 400
        # can't touch someone else's alert with your link
        assert c.patch(f"/api/manage/watches/{other['id']}", json={"paused": True}, headers=hdr).status_code == 404
        assert c.delete(f"/api/manage/watches/{other['id']}", headers=hdr).status_code == 404
        assert c.delete(f"/api/manage/watches/{w['id']}", headers=hdr).status_code == 204
        assert c.get("/api/manage", headers=hdr).json()["watches"] == []
        # expired links stop working
        from sqlalchemy import update
        with db.connect() as conn:
            conn.execute(update(db.manage_tokens).values(expires=dt.datetime(2000, 1, 1)))
        assert c.get("/api/manage", headers=hdr).status_code == 401
        assert c.get("/manage").status_code == 200


def test_telegram_qr_and_confirmation_email_button(monkeypatch):
    from app import notify
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test")
    monkeypatch.setattr(notify, "bot_username", lambda: "DodoFareTestBot")
    html_bodies = []
    monkeypatch.setattr(notify, "email_enabled", lambda: True)
    monkeypatch.setattr(notify, "send_email",
                        lambda to, subject, text, html_body=None, *a, **k: html_bodies.append(html_body) or True)
    depart = (TODAY + dt.timedelta(days=45)).isoformat()
    with TestClient(app) as c:
        w = c.post("/api/watches", json={"route": "KUL-SIN", "depart": depart, "telegram": True, "modes": ["lowest"],
                                         "email": "tg@example.com"}).json()
        assert w["telegram_qr"].startswith("/api/qr?data=")
        r = c.get(w["telegram_qr"])
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg") and b"<svg" in r.content
        assert c.get("/api/qr?data=https://evil.example.com/").status_code == 400
        assert "Connect Telegram" in html_bodies[-1] and "t.me/DodoFareTestBot" in html_bodies[-1]


def test_email_sender_shows_dodofare(monkeypatch):
    """The From header shows 'DodoFare'; the SMTP envelope uses the bare address (what Brevo checks)."""
    from app import notify
    seen = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, msg, from_addr=None, to_addrs=None):
            seen.update(frm=str(msg["From"]), envelope=from_addr, to=to_addrs)

    monkeypatch.setenv("SMTP_HOST", "smtp-relay.example.com")
    monkeypatch.setenv("SMTP_PORT", "2525")
    monkeypatch.setenv("SMTP_USER", "login@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    monkeypatch.setenv("SMTP_FROM", "DodoFare Alerts <dodofare.app@gmail.com>")
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    assert notify.send_email("a@example.com", "Hi", "text")
    assert seen == {"frm": "DodoFare <dodofare.app@gmail.com>", "envelope": "dodofare.app@gmail.com", "to": ["a@example.com"]}
    monkeypatch.setenv("SMTP_FROM", "dodofare.app@gmail.com")
    assert notify.sender_address() == "dodofare.app@gmail.com"


def test_exact_date_and_return_search(monkeypatch):
    from app.sources import travelpayouts as tp
    nxt = (TODAY.replace(day=1) + dt.timedelta(days=32)).replace(day=20)
    ret = nxt + dt.timedelta(days=7)
    monkeypatch.setattr(tp, "fetch_return", lambda o, d, a, b, **k: [
        {"depart": nxt, "return": ret, "price": 410.0, "carrier": "MH", "transfers": 0, "return_transfers": 0, "link": None},
        {"depart": nxt, "return": ret, "price": 380.0, "carrier": "EK", "transfers": 1, "return_transfers": 1, "link": None},
        {"depart": nxt, "return": ret, "price": 395.0, "carrier": "EK", "transfers": 1, "return_transfers": 1, "link": None}])
    with TestClient(app) as c:
        ingest.fetch_route_month("KUL-NRT", nxt.strftime("%Y-%m"), fetcher=fake_fetch)
        s = c.get(f"/api/search?origin=KUL&destination=NRT&date={nxt.isoformat()}").json()
        assert s["date"] == nxt.isoformat() and s["month"] == nxt.strftime("%Y-%m")
        assert c.get(f"/api/search?origin=KUL&destination=NRT&date={(TODAY - dt.timedelta(days=1)).isoformat()}").status_code == 400
        r = c.get(f"/api/search-return?origin=KUL&destination=LON&depart={nxt.isoformat()}&ret={ret.isoformat()}").json()
        assert [t["carrier"] for t in r["trips"]] == ["MH", "EK", "EK"] or r["trips"][0]["price"] <= r["trips"][-1]["price"]
        assert [a["carrier"] for a in r["airlines"]] == sorted([a["carrier"] for a in r["airlines"]], key=lambda c: {"EK": 0, "MH": 1}[c])
        # whole months work too; bad formats and backwards trips are refused
        assert c.get(f"/api/search-return?origin=KUL&destination=LON&depart={nxt:%Y-%m}&ret={ret:%Y-%m}").status_code == 200
        assert c.get(f"/api/search-return?origin=KUL&destination=LON&depart={ret.isoformat()}&ret={nxt.isoformat()}").status_code == 400
        assert c.get("/api/search-return?origin=KUL&destination=LON&depart=tomorrow&ret=later").status_code == 400


def test_airlines_known_to_fly_a_route(monkeypatch):
    from app.sources import schedules
    schedules._cache.update(at=0.0, out=None, city=None)
    routes = [
        {"airline_iata": "MH", "departure_airport_iata": "KUL", "arrival_airport_iata": "LHR", "codeshare": False, "transfers": 0},
        {"airline_iata": "EK", "departure_airport_iata": "KUL", "arrival_airport_iata": "DXB", "codeshare": False, "transfers": 0},
        {"airline_iata": "EK", "departure_airport_iata": "DXB", "arrival_airport_iata": "LGW", "codeshare": False, "transfers": 0},
        {"airline_iata": "QR", "departure_airport_iata": "KUL", "arrival_airport_iata": "DOH", "codeshare": False, "transfers": 0},
        {"airline_iata": "BA", "departure_airport_iata": "DOH", "arrival_airport_iata": "LHR", "codeshare": False, "transfers": 0},
        {"airline_iata": "XX", "departure_airport_iata": "KUL", "arrival_airport_iata": "LHR", "codeshare": True, "transfers": 0}]
    airports = [{"code": "LHR", "city_code": "LON"}, {"code": "LGW", "city_code": "LON"},
                {"code": "KUL", "city_code": "KUL"}, {"code": "DXB", "city_code": "DXB"}, {"code": "DOH", "city_code": "DOH"}]
    got = schedules.airlines_for("KUL", "LON", fetch_routes=lambda: routes, fetch_airports=lambda: airports)
    assert {"carrier": "MH", "direct": True, "via": []} in got
    assert {"carrier": "EK", "direct": False, "via": ["DXB"]} in got
    assert not any(g["carrier"] in ("QR", "BA", "XX") for g in got)   # different airlines per leg / codeshare excluded
    monkeypatch.setattr(schedules, "airlines_for", lambda o, d, **k: [{"carrier": "EK", "direct": False, "via": ["DXB"]}])
    with TestClient(app) as c:
        assert c.get("/api/route-airlines/KUL-LHR").json()[0]["carrier"] == "EK"
        assert c.get("/api/route-airlines/bad").status_code == 400


def test_target_sanity_and_live_error_metric(monkeypatch):
    from app import alerts, notify
    monkeypatch.setattr(alerts, "rates", lambda: RATES)
    monkeypatch.setattr(notify, "email_enabled", lambda: True)
    monkeypatch.setattr(notify, "send_email", lambda *a, **k: True)
    depart = (TODAY + dt.timedelta(days=30)).isoformat()
    with TestClient(app) as c:
        for bad in (0, -5):
            assert c.post("/api/watches", json={"route": "KUL-SIN", "depart": depart, "currency": "MYR", "target": bad,
                                                "email": "x@example.com"}).status_code == 422
        assert c.post("/api/watches", json={"route": "KUL-SIN", "depart": depart, "currency": "MYR", "target": 900000,
                                            "email": "x@example.com"}).status_code == 400   # absurd: ~225,000 USD
        st = c.get("/api/status").json()
        assert "model_mape_live" in st and "model_mae_live" in st
    # with enough real fares, the model reports its error on those alone
    import pandas as pd
    from app.model import FareForecaster
    rows = []
    for i in range(600):
        d0 = TODAY - dt.timedelta(days=i % 60)
        rows.append({"route": "A-B", "observed": d0, "depart": d0 + dt.timedelta(days=20 + i % 90),
                     "price": 100.0 + (i % 17), "is_sale": False, "live": i % 2 == 0})
    m = FareForecaster().fit(pd.DataFrame(rows))
    assert m.mape_live is not None and 0 <= m.mape_live < 1 and m.bases["A-B"] > 0
    # backtest: the same flight seen on consecutive days, forecast from its earlier price
    live = pd.DataFrame([{"route": "A-B", "depart": TODAY + dt.timedelta(days=40 + k), "observed": TODAY - dt.timedelta(days=j),
                          "price": 100.0 + k + j} for k in range(10) for j in range(5)])
    ev = m.backtest(live)
    assert ev["n"] == 40 and 0 <= ev["mape"] < 0.5 and ev["naive_mae"] > 0


def test_forecast_starts_from_real_price_and_never_trails_no_change_guess():
    import pandas as pd
    from app.model import FareForecaster
    rows = []
    for i in range(600):
        d0 = TODAY - dt.timedelta(days=i % 60)
        rows.append({"route": "A-B", "observed": d0, "depart": d0 + dt.timedelta(days=5 + i % 120),
                     "price": 80.0 + (i % 40) * 3, "is_sale": False, "live": True})
    m = FareForecaster().fit(pd.DataFrame(rows))
    # fares that never change: "no change" is perfect, so the tuned forecast must not do worse
    flat = pd.DataFrame([{"route": "A-B", "depart": TODAY + dt.timedelta(days=10 + k * 7), "observed": TODAY - dt.timedelta(days=j),
                          "price": 150.0 + k} for k in range(20) for j in range(8)])
    ev = m.backtest(flat)
    assert ev["n"] >= 30 and ev["mae"] <= ev["naive_mae"] + 1e-6
    # forecasts are anchored to today's real price
    adv = m.advise("A-B", TODAY + dt.timedelta(days=30), current_price=123.0, today=TODAY)
    assert adv["curve"][0]["price"] == 123.0 and adv["current_price"] == 123.0
    assert all(p["price"] > 0 for p in adv["curve"])


def test_affiliate_marker_exposed_only_when_valid(monkeypatch):
    from app.sources import travelpayouts
    with TestClient(app) as c:
        monkeypatch.delenv("TRAVELPAYOUTS_MARKER", raising=False)
        assert c.get("/api/alerts/config").json()["affiliate_marker"] is None
        monkeypatch.setenv("TRAVELPAYOUTS_MARKER", " 123456 ")
        assert c.get("/api/alerts/config").json()["affiliate_marker"] == "123456"
        for bad in ("12ab", "1&x=2", "<script>", "1" * 13, "\u0661\u0662"):
            monkeypatch.setenv("TRAVELPAYOUTS_MARKER", bad)
            assert travelpayouts.affiliate_marker() is None
        monkeypatch.setenv("TRAVELPAYOUTS_MARKER", "123456")
        assert travelpayouts.with_marker("https://www.aviasales.com/search/KUL0112LHR1?t=x") ==             "https://www.aviasales.com/search/KUL0112LHR1?t=x&marker=123456"
        assert travelpayouts.with_marker("https://www.aviasales.com/search/KUL0112LHR1") ==             "https://www.aviasales.com/search/KUL0112LHR1?marker=123456"
        assert travelpayouts.with_marker("https://www.aviasales.com/s?t=x&marker=9") == "https://www.aviasales.com/s?t=x&marker=9"
        assert travelpayouts.with_marker("https://www.google.com/x") == "https://www.google.com/x"
        assert travelpayouts.with_marker(None) is None


def test_telegram_connect_and_webhook_security(monkeypatch):
    from app import notify, security
    replies = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test")
    monkeypatch.setattr(notify, "bot_username", lambda: "DodoFareTestBot")
    monkeypatch.setattr(notify, "send_telegram", lambda chat, text, buttons=None: replies.append((chat, text)) or True)
    depart = (TODAY + dt.timedelta(days=40)).isoformat()
    with TestClient(app) as c:
        w = c.post("/api/watches", json={"route": "KUL-SIN", "depart": depart, "telegram": True, "modes": ["best_time"]}).json()
        assert w["telegram_link"].startswith("https://t.me/DodoFareTestBot?start=w")
        payload = w["telegram_link"].split("start=")[1]
        upd = {"message": {"chat": {"id": 555}, "text": f"/start {payload}"}}
        # calls without Telegram's secret header are refused
        assert c.post("/api/telegram/webhook", json=upd).status_code == 403
        hdr = {"X-Telegram-Bot-Api-Secret-Token": security.telegram_secret("123:test")}
        assert c.post("/api/telegram/webhook", json=upd, headers=hdr).status_code == 200
        assert "Connected" in replies[-1][1]
        assert c.get(f"/api/watches?tokens={w['token']}").json()["watches"][0]["has_telegram"]
        # a forged start payload doesn't link anything
        c.post("/api/telegram/webhook", json={"message": {"chat": {"id": 777}, "text": f"/start w{w['id']}_{'0' * 32}"}}, headers=hdr)
        assert "Hi!" in replies[-1][1]
        c.post("/api/telegram/webhook", json={"message": {"chat": {"id": 555}, "text": "/stop"}}, headers=hdr)
        assert not c.get(f"/api/watches?tokens={w['token']}").json()["watches"][0]["has_telegram"]


def test_telegram_paired_with_email_after_confirmation(monkeypatch):
    from app import alerts, notify, security
    replies, mails = [], []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test")
    monkeypatch.setattr(notify, "bot_username", lambda: "DodoFareTestBot")
    monkeypatch.setattr(notify, "email_enabled", lambda: True)
    monkeypatch.setattr(notify, "send_email", lambda to, subject, *a, **k: mails.append((to, subject)) or True)
    monkeypatch.setattr(notify, "send_telegram", lambda chat, text, buttons=None: replies.append((chat, text)) or True)
    monkeypatch.setattr(alerts, "rates", lambda: RATES)
    from app import main as main_mod
    main_mod._hits.clear()   # earlier tests used up this test client's alert-creation rate limit
    hdr = {"X-Telegram-Bot-Api-Secret-Token": security.telegram_secret("123:test")}
    d1, d2 = (TODAY + dt.timedelta(days=50)).isoformat(), (TODAY + dt.timedelta(days=60)).isoformat()
    with TestClient(app) as c:
        w = c.post("/api/watches", json={"route": "PEN-BKK", "depart": d1, "currency": "MYR", "target": 500, "telegram": True,
                                         "modes": ["target", "best_time", "lowest", "weekly"], "email": "pair@example.com"}).json()
        assert w["email_confirmation_sent"] and not w["telegram_connected"]
        start = w["telegram_link"].split("start=")[1]
        c.post("/api/telegram/webhook", json={"message": {"chat": {"id": 9001}, "text": f"/start {start}"}}, headers=hdr)
        msg = replies[-1][1]
        # every chosen alert type and the real limits are listed; pairing waits for the email confirmation
        assert "RM500" in msg and "best time to buy" in msg and "lowest price" in msg and "weekly" in msg
        assert "once a week" in msg and "Once you confirm" in msg
        assert alerts.linked_chat("pair@example.com") is None
        c.get(f"/api/watches/confirm?w={w['id']}&s={security.sign('confirm', w['id'])}")
        assert alerts.linked_chat("pair@example.com") == "9001"
        # a new alert for the same address goes to Telegram straight away: no QR, no re-linking
        w2 = c.post("/api/watches", json={"route": "KUL-SIN", "depart": d2, "modes": ["lowest"], "telegram": True,
                                          "email": "pair@example.com"}).json()
        assert w2["telegram_connected"] and w2["telegram_link"] is None and w2["email_already_confirmed"]
        assert mails[-1][1].startswith("Alert set")
        assert c.get(f"/api/watches?tokens={w2['token']}").json()["watches"][0]["has_telegram"]
        # the manage page shows it and can unlink it
        link = alerts.create_manage_link("pair@example.com", alerts.MANAGE_TTL_REQUEST)
        tok = {"X-Manage-Token": link.split("#t=")[1]}
        assert c.get("/api/manage", headers=tok).json()["telegram_connected"]
        assert c.delete("/api/manage/telegram", headers=tok).status_code == 204
        got = c.get("/api/manage", headers=tok).json()
        assert not got["telegram_connected"] and not any(x["has_telegram"] for x in got["watches"])


def test_return_trips_stay_combos_and_forecast(monkeypatch):
    from app.sources import travelpayouts as tp
    nxt = (TODAY.replace(day=1) + dt.timedelta(days=32)).replace(day=20)
    trips = [{"depart": nxt, "return": nxt, "price": 200.0, "carrier": "AK", "transfers": 0, "return_transfers": 0, "link": None},
             {"depart": nxt, "return": nxt + dt.timedelta(days=1), "price": 210.0, "carrier": "AK", "transfers": 0, "return_transfers": 0, "link": None},
             {"depart": nxt, "return": nxt + dt.timedelta(days=3), "price": 260.0, "carrier": "MH", "transfers": 0, "return_transfers": 0, "link": None},
             {"depart": nxt - dt.timedelta(days=7), "return": nxt, "price": 300.0, "carrier": "MH", "transfers": 0, "return_transfers": 0, "link": None}]
    monkeypatch.setattr(tp, "fetch_return", lambda o, d, a, b, **k: [
        t for t in trips if (len(a) == 7 or t["depart"].isoformat() == a) and (len(b) == 7 or t["return"].isoformat() == b)])

    def two_way_fetch(origin, dest, month, client=None):
        y, m = map(int, month.split("-"))
        return [{"depart": dt.date(y, m, 20), "price": 42.0 if origin == "KUL" else 55.0, "carrier": "AK" if origin == "KUL" else "OD",
                 "flight_number": "1", "transfers": 0, "link": "https://www.aviasales.com/search/x"},
                {"depart": dt.date(y, m, 27), "price": 61.0, "carrier": "OD", "flight_number": "2", "transfers": 0,
                 "link": "https://www.aviasales.com/search/y"}]
    with TestClient(app) as c:
        for r in ("KUL-PEN", "PEN-KUL"):
            ingest.fetch_route_month(r, nxt.strftime("%Y-%m"), fetcher=two_way_fetch)
        # whole month: same-day and next-day returns are dropped by the default 2-night minimum
        m = c.get(f"/api/search-return?origin=KUL&destination=PEN&depart={nxt:%Y-%m}&ret={nxt:%Y-%m}").json()
        assert all(t["nights"] >= 2 for t in m["trips"]) and m["min_nights"] == 2
        assert {s["label"] for s in m["by_stay"]} == {"Weekend", "About a week"}
        # mix and match: out on AK, back on OD, as two one-ways, cheaper than any round trip found
        cmb = m["combos"][0]
        assert cmb["out"]["carrier"] == "AK" and cmb["back"]["carrier"] == "OD" and cmb["mixed"]
        assert cmb["price"] == 42.0 + 61.0 and cmb["nights"] == 7 and cmb["saving_vs_return"] > 0
        assert cmb["out"]["link"] and cmb["back"]["link"]
        # forecast for both legs plus the total
        fc = m["forecast"]
        assert fc and fc["out"]["route"] == "KUL-PEN" and fc["back"]["route"] == "PEN-KUL"
        assert fc["total_now"] == 103.0 and fc["action"] in ("BUY", "WAIT")
        # exact dates: that exact trip is shown even when it isn't cheap
        e = c.get(f"/api/search-return?origin=KUL&destination=PEN&depart={nxt.isoformat()}"
                  f"&ret={(nxt + dt.timedelta(days=3)).isoformat()}").json()
        assert e["exact"] and [t["price"] for t in e["trips"]] == [260.0] and e["by_stay"] == [] and not e["nearby"]
        # nothing cached for exactly the chosen dates: the closest dates are shown, clearly flagged
        n = c.get(f"/api/search-return?origin=KUL&destination=PEN&depart={nxt.isoformat()}"
                  f"&ret={(nxt + dt.timedelta(days=4)).isoformat()}").json()
        assert n["nearby"] and n["trips"][0]["return"] == (nxt + dt.timedelta(days=3)).isoformat()
        assert n["combos"] and n["combos"][0]["back"]["date"] == (nxt + dt.timedelta(days=7)).isoformat()
        # a custom minimum stay is respected
        s = c.get(f"/api/search-return?origin=KUL&destination=PEN&depart={nxt:%Y-%m}&ret={nxt:%Y-%m}&min_nights=5").json()
        assert all(t["nights"] >= 5 for t in s["trips"]) and all(x["nights"] >= 5 for x in s["combos"])


def test_drops_panel_is_never_empty_when_there_are_live_prices():
    with TestClient(app) as c:
        ingest.fetch_route_month("KUL-SIN", (TODAY + dt.timedelta(days=40)).strftime("%Y-%m"), fetcher=fake_fetch)
        from app import main as main_mod
        main_mod._cache.clear()
        got = c.get("/api/drops").json()
        assert isinstance(got, list) and len(got) >= 1
        for d in got:
            assert d["kind"] in ("drop", "near", "buy_now")
            assert d["kind"] == "buy_now" or d["confidence"] in ("high", "medium", "low")


def test_security_headers_rate_limit_and_body_cap():
    with TestClient(app) as c:
        r = c.get("/")
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-frame-options"] == "DENY" and "max-age" in r.headers["strict-transport-security"]
        assert c.get("/docs").status_code == 404             # developer docs are off on the public site
        big = "x" * 20000
        assert c.post("/api/watches", content=big, headers={"content-type": "application/json"}).status_code == 413


def test_weekly_popular_routes():
    with TestClient(app) as c:
        from sqlalchemy import delete
        with db.connect() as conn:   # start from a clean week (other tests also log searches)
            conn.execute(delete(db.search_events))
        for _ in range(5):
            ingest.register_search("KUL-CDG")
        rows = ingest.compute_popular(directions=lambda hub, client=None: ["LON", "PAR"] if hub == "KUL" else [])
        codes = [r["code"] for r in rows]
        assert codes[0] == "KUL-CDG"           # 5 searches x2 = 10 beats the #1 worldwide route (8)
        assert "KUL-LON" in codes and "KUL-PAR" in codes
        api = c.get("/api/routes").json()
        assert api[0]["code"] == "KUL-CDG" and "searches" in api[0]["reason"]
        assert "KUL-LON" in ingest.tracked_routes()
        # variety: one destination can't take over the list, and each origin appears at most twice
        rows = ingest.compute_popular(directions=lambda hub, client=None: ["MOW", "BKK", "TAS"])
        dests = [r["code"][4:] for r in rows if r["worldwide"]]
        assert len(dests) == len(set(dests))
        origins = [r["code"][:3] for r in rows if r["worldwide"]]
        assert max(origins.count(o) for o in set(origins)) <= 2


def test_worldwide_search_any_route(monkeypatch):
    monkeypatch.setattr(travelpayouts, "enabled", lambda: True)
    calls = []
    monkeypatch.setattr(travelpayouts, "fetch_month",
                        lambda o, d, m, client=None: calls.append((o, d, m)) or fake_fetch(o, d, m))
    nxt = (TODAY.replace(day=1) + dt.timedelta(days=32)).strftime("%Y-%m")
    with TestClient(app) as c:
        s = c.get(f"/api/search?origin=kul&destination=CDG&month={nxt}").json()
        assert s["route"]["code"] == "KUL-CDG" and s["route"]["dest_name"] == "Paris"
        assert s["route"]["dest_coords"] == [49.0, 2.55]
        assert s["fares"] and s["fares"][0]["price"] == 42.0 and s["fares"][0]["expected"] > 0
        assert s["summary"]["advice"]["action"] in {"BUY", "WAIT"}
        # a repeat search within 15 minutes is served from the database, not the API
        c.get(f"/api/search?origin=KUL&destination=CDG&month={nxt}")
        assert len(calls) == 1
        # the searched route is now tracked and appears in popular routes
        assert "KUL-CDG" in ingest.tracked_routes()
        assert any(r["code"] == "KUL-CDG" for r in c.get("/api/routes").json())
        # forecasts now work for this brand-new route
        f = c.get(f"/api/forecast/KUL-CDG?depart={s['fares'][0]['depart']}").json()
        assert f["action"] in {"BUY", "WAIT"} and f["typical_price"] > 0

        assert c.get("/api/search?origin=KUL&destination=KUL").status_code == 400
        assert c.get("/api/search?origin=KUL&destination=CDG&month=1999-01").status_code == 400
        assert isinstance(c.get("/api/drops").json(), list)


def multi_airline_fetch(origin, dest, month, client=None):
    """Several airlines per date, so the comparison has something to compare."""
    y, m = map(int, month.split("-"))
    out = []
    for day in (10, 20):
        for carrier, price in (("MH", 300.0), ("AK", 180.0), ("MK", 420.0), ("AK", 199.0)):
            out.append({"depart": dt.date(y, m, day), "price": price + day, "carrier": carrier,
                        "flight_number": "1", "transfers": 0 if carrier == "MH" else 1,
                        "link": f"https://www.aviasales.com/search/{carrier}"})
    return out


def test_compare_airlines_fast_refresh_and_background(monkeypatch):
    monkeypatch.setattr(travelpayouts, "enabled", lambda: True)
    monkeypatch.setattr(travelpayouts, "fetch_month", multi_airline_fetch)
    nxt = (TODAY.replace(day=1) + dt.timedelta(days=32)).strftime("%Y-%m")
    with TestClient(app) as c:
        s = c.get(f"/api/search?origin=SIN&destination=MRU&month={nxt}").json()
        day = s["fares"][0]
        assert day["price"] == 190.0 and day["carrier"] == "AK"           # cheapest of all airlines
        assert [o["carrier"] for o in day["offers"]] == ["AK", "MH", "MK"]  # one (cheapest) offer per airline
        assert [a["carrier"] for a in s["airlines"]] == ["AK", "MH", "MK"]
        assert s["airlines"][0]["dates"] == 2

        # the page's own 1-minute refresh doesn't count as a search
        from sqlalchemy import func, select
        def events():
            with db.connect() as conn:
                return conn.execute(select(func.count()).select_from(db.search_events)
                                    .where(db.search_events.c.route == "SIN-MRU")).scalar()
        before = events()
        c.get(f"/api/search?origin=SIN&destination=MRU&month={nxt}&background=1")
        assert events() == before

        # the fast refresh covers recently searched routes
        assert "SIN-MRU" in ingest.quick_routes()
        assert ingest.quick_refresh(fetcher=multi_airline_fetch) > 0


def test_how_it_works_page():
    with TestClient(app) as c:
        r = c.get("/how")
        assert r.status_code == 200 and "How it works" in r.text
        assert "script-src 'self'" in r.headers["content-security-policy"]


def test_places_and_rates(monkeypatch):
    monkeypatch.setattr(rates, "_cache", {"at": 0.0, "data": None})
    with TestClient(app) as c:
        p = c.get("/api/places?q=paris").json()
        assert p[0]["code"] == "CDG" and p[0]["country"] == "France"
        assert c.get("/api/places?q=a").json() == []   # too short: no external call
        r = rates.get_rates(fetch=lambda: {"result": "success", "time_last_update_utc": "x",
                                           "rates": {"USD": 1, "MYR": 4.1}})
        assert r["rates"]["MYR"] == 4.1
        assert c.get("/api/rates").json()["rates"]["MYR"] == 4.1   # served from cache


def test_model_drop_outlook_and_new_route():
    from app.main import model
    m = model()
    far = TODAY + dt.timedelta(days=150)
    (drop, day), = m.drop_outlook([(300.0, far)])
    assert -1 < drop < 1 and TODAY <= day < far
    adv = m.advise("ZZZ-YYY", far, base=300.0)
    assert adv["typical_price"] == 300.0 and adv["expected_low"] > 0


def test_old_v1_model_is_replaced_on_load():
    import pickle
    import types

    from sqlalchemy import insert

    from app import main
    with TestClient(app):
        with db.connect() as c:   # a model saved by v1 has no per-route bases
            c.execute(insert(db.model_store), {"mae": 1.0, "rows_trained": 1,
                                               "blob": pickle.dumps(types.SimpleNamespace(mae=1.0))})
        main._load_latest_model()
        assert hasattr(main.model(), "bases") and main.model().bases


def test_refresh_lock_runs_once_per_interval():
    with TestClient(app):
        assert db.try_acquire("unit-test-job", 600) is True
        assert db.try_acquire("unit-test-job", 600) is False   # second caller is refused
        assert db.try_acquire("unit-test-job", 0) is True       # interval elapsed -> allowed


def test_synthetic_is_calibrated_to_live_prices():
    import pandas as pd
    obs = TODAY
    rows = [{"route": "A-B", "observed": obs, "depart": obs + dt.timedelta(days=30), "price": 400.0,
             "is_sale": False, "source": "synthetic"} for _ in range(20)]
    rows += [{"route": "A-B", "observed": obs, "depart": obs + dt.timedelta(days=30), "price": 100.0,
              "is_sale": False, "source": "travelpayouts"} for _ in range(20)]
    rows += [{"route": "C-D", "observed": obs, "depart": obs + dt.timedelta(days=30), "price": 400.0,
              "is_sale": False, "source": "synthetic"} for _ in range(20)]
    out = ingest.calibrate_synthetic(pd.DataFrame(rows))
    assert set(out.loc[out.route == "A-B", "price"]) == {100.0}   # scaled down to the real level
    assert set(out.loc[out.route == "C-D", "price"]) == {400.0}   # no live data -> untouched


def test_db_url_normalisation(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db?sslmode=require")
    assert db._url() == "postgresql+psycopg://u:p@host/db?sslmode=require"


def test_retention_and_production_key_guard(monkeypatch):
    from app import security
    old = TODAY - dt.timedelta(days=500)
    with db.connect() as c:
        c.execute(db.fares.insert(), {"route": "ZZZ-YYY", "observed": old, "depart": old + dt.timedelta(days=10),
                                      "price": 99.0, "is_sale": False, "source": "travelpayouts"})
    out = ingest.run_retention()
    assert out["fares"] >= 1
    with db.connect() as c:
        assert not c.execute(db.fares.select().where(db.fares.c.route == "ZZZ-YYY")).first()
    # on the real site, links are never signed with the public development key
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError):
        security.sign("confirm", 1)

def test_rate_limit_ignores_fake_forwarded_for():
    from app import main as main_mod
    main_mod._hits.clear()
    with TestClient(app) as c:
        codes = [c.post("/api/manage/request", json={"email": "nobody@example.com"},
                        headers={"X-Forwarded-For": f"203.0.113.{i}, 198.51.100.7"}).status_code for i in range(7)]
        assert codes[:5] == [200] * 5 and 429 in codes[5:]
        assert c.get("/api/health", headers={"CF-Connecting-IP": "198.51.100.9"}).headers["X-RateLimit-Source"] == "cf"