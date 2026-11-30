# Copyright (c) 2026 Faryaan Khan
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""DodoFare API: worldwide flight search, live fares, ML forecasts, predicted drops and alerts.

Scaling design
* Stateless web workers: all state lives in the shared database (Postgres in production),
  so you can run as many workers/instances as traffic needs.
* Price refreshes and model training run in a background thread guarded by a DB lock, so only
  one server refreshes at a time. The trained model is stored in the database and every worker
  reloads it when a newer one appears.
* Read endpoints are cached in memory briefly, responses are gzip-compressed, and the endpoints
  that call the external fare API are rate-limited per visitor.
"""
from __future__ import annotations

import asyncio
import collections
import datetime as dt
import hmac
import logging
import os
import re
import secrets
import threading
import time
from urllib.parse import quote
from contextlib import asynccontextmanager

import numpy as np
import pandas as pd
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, delete, func, insert, or_, select, update

from . import __version__, alerts, db, ingest, notify, security
from .model import FareForecaster
from .sources import rates as fx
from .sources import travelpayouts
from .synthetic import EVENTS

log = logging.getLogger("skyward")
logging.getLogger("skyward").setLevel(logging.INFO)          # our own messages show in Render's logs
if not logging.getLogger("skyward").handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.getLogger("skyward").addHandler(_h)
STATE: dict = {"model": None, "model_id": None, "model_created": None}
FRONTEND = os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
MODEL_POLL_SECONDS = int(os.getenv("MODEL_POLL_SECONDS", "120"))
CACHE_SECONDS = int(os.getenv("CACHE_SECONDS", "60"))
REFRESH_MINUTES = int(os.getenv("REFRESH_MINUTES", "15"))
AUTO_REFRESH = os.getenv("AUTO_REFRESH", "1") != "0"
SEARCH_LIMIT_PER_MIN = int(os.getenv("SEARCH_LIMIT_PER_MIN", "20"))
API_LIMIT_PER_MIN = int(os.getenv("API_LIMIT_PER_MIN", "240"))
MAX_BODY_BYTES = 16 * 1024
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "0") == "1"   # API docs are for developers; off on the public site
IATA = re.compile(r"^[A-Z]{3}$")
ROUTE_RE = re.compile(r"^[A-Z]{3}-[A-Z]{3}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_cache: dict[str, tuple[float, object]] = {}


def cached(key: str, fn, seconds: int | None = None):
    ttl = CACHE_SECONDS if seconds is None else seconds
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.monotonic(), val)
    return val


# ---- simple per-visitor rate limit for endpoints that hit the external fare API ----
_hits: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_hits_lock = threading.Lock()


def client_ip(request: Request) -> tuple[str, str]:
    """The visitor's real IP for rate limiting, and where it came from.

    Anyone can send a fake X-Forwarded-For, so its left-most entry (what the proxy-header middleware
    picks) can't be trusted. The site sits behind Cloudflare, which sets CF-Connecting-IP itself and
    blocks requests that try to set it, so that header is used first. Without it, the right-most
    X-Forwarded-For entry (added by our own proxy) is used, then the socket address."""
    h = request.headers
    for name, src in (("cf-connecting-ip", "cf"), ("true-client-ip", "tci")):
        v = (h.get(name) or "").strip()
        if v and len(v) <= 45:
            return v, src
    xff = [p.strip() for p in (h.get("x-forwarded-for") or "").split(",") if p.strip()]
    if xff and len(xff[-1]) <= 45:
        return xff[-1], "xff"
    return (request.client.host if request.client else "?"), "peer"


def _rate_limit(request: Request, bucket: str, per_minute: int) -> None:
    ip, _ = client_ip(request)
    now = time.monotonic()
    with _hits_lock:
        q = _hits[f"{bucket}:{ip}"]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            raise HTTPException(429, "Too many searches. Please wait a minute and try again.")
        q.append(now)


# ---- model lifecycle ----

def _load_latest_model() -> bool:
    """Load the newest stored model; train one if the database has none. Returns True if changed."""
    newest = db.latest_model_id()
    if newest is None:
        ingest.retrain()
        newest = db.latest_model_id()
    if newest == STATE["model_id"]:
        return False
    mid, created, mdl = db.load_model()
    if not hasattr(mdl, "bases"):  # a model saved by v1 (different features): retrain
        mdl = ingest.retrain()
        mid, created, _ = db.load_model()
    STATE.update(model=mdl, model_id=mid, model_created=created)
    _cache.clear()
    return True


async def _model_watcher():
    while True:
        await asyncio.sleep(MODEL_POLL_SECONDS)
        try:
            if await asyncio.to_thread(_load_latest_model):
                log.info("loaded newer model %s", STATE["model_id"])
        except Exception as e:  # keep serving with the current model
            log.warning("model reload failed: %s", e)


def _refresh_job() -> bool:
    """Run a price refresh if no worker/instance has started one in the last interval."""
    if not db.try_acquire("refresh", REFRESH_MINUTES * 60 - 60):
        return False
    try:
        ingest.run_refresh()
        _load_latest_model()
    except Exception as e:
        log.warning("refresh failed: %s", e)
    return True


QUICK_SECONDS = int(os.getenv("QUICK_REFRESH_SECONDS", "120"))


def _quick_job() -> bool:
    """Fast price refresh for the busiest routes (~every 2 min). Only one server runs it at a time."""
    if not db.try_acquire("quick", QUICK_SECONDS - 10):
        return False
    try:
        n = ingest.quick_refresh()
        if n:
            ingest.check_watches(model())  # anti-spam rules still apply
            for k in [k for k in _cache if k.startswith(("live:", "deals", "drops", "status"))]:
                _cache.pop(k, None)
    except Exception as e:
        log.warning("quick refresh failed: %s", e)
    return True


async def _auto_refresh():
    """Every worker checks every 30 s; shared DB locks let only one server run each job."""
    while True:
        try:
            await asyncio.to_thread(_refresh_job)   # full: all routes, 3-6 months, retrain (every 15 min)
            await asyncio.to_thread(_quick_job)     # fast: active routes, 2 months (every ~2 min)
        except Exception as e:
            log.warning("auto refresh error: %s", e)
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    ingest.seed_featured_routes()
    _load_latest_model()
    tasks = [asyncio.create_task(_model_watcher())]
    if notify.telegram_enabled():
        tasks.append(asyncio.create_task(asyncio.to_thread(notify.setup_telegram_webhook)))
    if travelpayouts.enabled():  # look up city names/coordinates for routes that lack them
        tasks.append(asyncio.create_task(asyncio.to_thread(ingest.fill_route_meta)))
    if AUTO_REFRESH:
        tasks.append(asyncio.create_task(_auto_refresh()))
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="DodoFare", version=__version__, lifespan=lifespan,
              description="Worldwide live flight prices, ML fare forecasts and price alerts.",
              docs_url="/docs" if ENABLE_DOCS else None, redoc_url=None,
              openapi_url="/openapi.json" if ENABLE_DOCS else None)
app.add_middleware(GZipMiddleware, minimum_size=1000)

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://cdn.jsdelivr.net",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src https://fonts.gstatic.com",
    "img-src 'self' data: blob: https://cdn.jsdelivr.net",
    "connect-src 'self' https://cdn.jsdelivr.net",
    "worker-src 'self' blob:",
    "object-src 'none'", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'none'",
])
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


@app.middleware("http")
async def guard(request: Request, call_next):
    """Basic protection for every request: body size cap, per-visitor API rate limit, security headers."""
    path = request.url.path
    if request.method in ("POST", "PUT", "PATCH") and int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        return JSONResponse({"detail": "Request too large"}, status_code=413)
    if path.startswith("/api/") and path != "/api/telegram/webhook":
        try:
            _rate_limit(request, "api", API_LIMIT_PER_MIN)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, status_code=429, headers={"Retry-After": "60"})
    resp = await call_next(request)
    if path == "/api/health":   # which source the rate limiter trusts (no IP is revealed)
        resp.headers["X-RateLimit-Source"] = client_ip(request)[1]
    for k, v in SECURITY_HEADERS.items():
        if k == "Content-Security-Policy" and path in ("/docs", "/openapi.json"):
            continue  # Swagger UI needs its own inline scripts (docs are off in production)
        resp.headers.setdefault(k, v)
    return resp


def model() -> FareForecaster:
    return STATE["model"]


# ---- helpers ----

def _check_route(route: str) -> str:
    route = route.upper()
    if not ROUTE_RE.match(route) or route[:3] == route[4:]:
        raise HTTPException(400, "Route must look like KUL-LHR (two different 3-letter airport or city codes)")
    return route


def _require_admin(token: str | None) -> None:
    expected = os.getenv("ADMIN_TOKEN")
    if not expected or not token or not hmac.compare_digest(token, expected):
        raise HTTPException(403, "Admin token required")


def _live_base(route: str) -> float | None:
    """Typical price for a route from its real fares (median of the latest snapshot)."""
    f = db.fares.c
    with db.connect() as c:
        day = c.execute(select(func.max(f.observed)).where(and_(f.route == route, f.source != "synthetic"))).scalar()
        if day is None:
            return None
        prices = [r[0] for r in c.execute(select(f.price).where(and_(
            f.route == route, f.source != "synthetic", f.observed == day)))]
    return float(pd.Series(prices).median()) if prices else None


def _route_base(route: str) -> float | None:
    return model().base(route) or _live_base(route)


def _route_meta(codes: list[str]) -> dict[str, dict]:
    if not codes:
        return {}
    with db.connect() as c:
        return {r["code"]: r for r in db.rows(c.execute(select(db.routes).where(db.routes.c.code.in_(codes))))}


def _meta_out(code: str, meta: dict | None) -> dict:
    m = meta or {}
    return {
        "code": code, "origin": code[:3], "dest": code[4:],
        "origin_name": m.get("origin_name") or code[:3], "dest_name": m.get("dest_name") or code[4:],
        "origin_country": m.get("origin_country"), "dest_country": m.get("dest_country"),
        "origin_coords": [m.get("origin_lat"), m.get("origin_lon")],
        "dest_coords": [m.get("dest_lat"), m.get("dest_lon")],
        "featured": bool(m.get("featured")), "searches": m.get("searches") or 0,
    }


def _iso(x):
    return x.isoformat() if x is not None else None


# ---- info endpoints ----

@app.get("/api/health")
def health():
    m = model()
    return {"ok": True, "version": __version__, "model_mae": m.mae, "model_id": STATE["model_id"]}


@app.get("/api/status")
def status():
    """When prices were last refreshed and how much live data there is."""
    def build():
        f = db.fares.c
        with db.connect() as c:
            last = c.execute(select(func.max(f.fetched_at)).where(f.source != "synthetic")).scalar()
            by_source = dict(c.execute(select(f.source, func.count()).group_by(f.source)).all())
            live_routes = c.execute(select(func.count(func.distinct(f.route))).where(f.source != "synthetic")).scalar()
            pop_updated = c.execute(select(func.max(db.popular.c.updated))).scalar()
            pop_count = c.execute(select(func.count()).select_from(db.popular)).scalar()
        return {
            "version": __version__,
            "live": bool(last),
            "last_updated": _iso(last),
            "rows_by_source": by_source,
            "routes_live": live_routes,
            "popular_routes": pop_count, "popular_updated": _iso(pop_updated),
            "model_trained_at": _iso(STATE["model_created"]),
            "model_mae": model().mae,
            "model_mape": getattr(model(), "mape", None),
            "model_mae_live": getattr(model(), "mae_live", None),
            "forecast_eval": getattr(model(), "forecast_eval", None),
            "model_mape_live": getattr(model(), "mape_live", None),
        }
    return cached("status", build)


@app.get("/api/rates")
def rates(response: Response):
    """USD-based exchange rates for showing prices in any currency."""
    response.headers["Cache-Control"] = "public, max-age=3600"
    return fx.get_rates()


@app.get("/api/places")
def places(q: str, request: Request, response: Response):
    """Autocomplete cities and airports anywhere in the world."""
    q = q.strip()
    if not 2 <= len(q) <= 40:
        return []
    _rate_limit(request, "places", 90)
    response.headers["Cache-Control"] = "public, max-age=86400"
    try:
        return cached(f"places:{q.lower()}", lambda: travelpayouts.autocomplete(q), seconds=86400)
    except Exception as e:
        log.warning("places lookup failed: %s", e)
        raise HTTPException(502, "Airport search is temporarily unavailable")


@app.get("/api/routes")
def routes():
    """This week's popular routes (DodoFare searches + worldwide demand), then featured routes."""
    def build():
        with db.connect() as c:
            pop = db.rows(c.execute(select(db.popular).order_by(db.popular.c.rank)))
            meta = _route_meta([p["code"] for p in pop])
            featured = db.rows(c.execute(select(db.routes).where(db.routes.c.featured.is_(True))))
        out = [{**_meta_out(p["code"], meta.get(p["code"])), "rank": p["rank"],
                "reason": "Trending worldwide" if p["worldwide"] and not p["user_searches"]
                else f"{p['user_searches']} searches this week" if not p["worldwide"]
                else f"Trending · {p['user_searches']} searches", "updated": _iso(p["updated"])} for p in pop]
        seen = {o["code"] for o in out}
        out += [{**_meta_out(r["code"], r), "rank": None, "reason": "Featured", "updated": None}
                for r in featured if r["code"] not in seen]
        return out
    return cached("routes", build)


@app.get("/api/airports")
def airports(response: Response):
    """Every flightable airport in the world (for the interactive globe). Cached for a day."""
    response.headers["Cache-Control"] = "public, max-age=86400"
    try:
        return cached("airports", travelpayouts.airports, seconds=86400)
    except Exception as e:
        log.warning("airports load failed: %s", e)
        raise HTTPException(502, "Airport list is temporarily unavailable")


@app.get("/api/events")
def events():
    return [{"name": k, "month": m, "day": d, "window_days": w, "multiplier": x} for k, (m, d, w, x) in EVENTS.items()]


# ---- search ----

@app.get("/api/search")
def search(origin: str, destination: str, request: Request, month: str | None = None, date: dt.date | None = None,
           background: bool = False):
    """Live fares for any city pair for one month (or around one exact date), with the model's view of each date."""
    o, d = origin.strip().upper(), destination.strip().upper()
    if not (IATA.match(o) and IATA.match(d)) or o == d:
        raise HTTPException(400, "Choose two different cities or airports")
    today = dt.date.today()
    if date is not None:
        if date <= today or date > today + dt.timedelta(days=366):
            raise HTTPException(400, "Choose a date within the next 12 months")
        month = f"{date.year:04d}-{date.month:02d}"
    month = month or f"{today.year:04d}-{today.month:02d}"
    if not MONTH_RE.match(month):
        raise HTTPException(400, "Month must look like 2027-01")
    start, end = ingest._month_bounds(month)
    if end <= today or start > today + dt.timedelta(days=366):
        raise HTTPException(400, "Choose a month within the next 12 months")
    route = f"{o}-{d}"

    _rate_limit(request, "search", SEARCH_LIMIT_PER_MIN)
    if background:   # the page's own auto-refresh: keep prices fresh but don't count it as a search
        ingest.ensure_route(route)
    else:
        ingest.register_search(route)
    if travelpayouts.enabled() and not ingest.month_is_fresh(route, month):
        try:
            ingest.fetch_route_month(route, month)
        except Exception as e:
            log.warning("search fetch failed %r %r: %s", route, month, e)
    for k in [k for k in _cache if k.startswith(("routes", "drops", "deals", "status", f"live:{route}"))]:
        _cache.pop(k, None)

    f = db.fares.c
    with db.connect() as c:
        day = c.execute(select(func.max(f.observed)).where(and_(
            f.route == route, f.source != "synthetic", f.depart >= start, f.depart < end))).scalar()
        rows = db.rows(c.execute(
            select(f.depart, f.price, f.carrier, f.flight_number, f.transfers, f.link, f.fetched_at)
            .where(and_(f.route == route, f.source != "synthetic", f.observed == day,
                        f.depart >= max(start, today + dt.timedelta(days=1)), f.depart < end))
            .order_by(f.depart))) if day else []
    meta = _meta_out(route, _route_meta([route]).get(route))
    base = _route_base(route)
    out = {"route": meta, "month": month, "date": _iso(date), "fares": [], "summary": None,
           "fetched_at": _iso(max((r["fetched_at"] for r in rows if r["fetched_at"]), default=None))}
    if not rows:
        return out
    m = model()
    expected = m.predict_frame(pd.DataFrame({"route": route, "depart": [r["depart"] for r in rows],
                                             "observed": today}), bases={route: base})
    outlooks = m.drop_outlook([(base, r["depart"]) for r in rows])
    offers = _offers(route, start, end)
    for r, e, (drop, best_day) in zip(rows, expected, outlooks):
        out["fares"].append({
            "depart": r["depart"].isoformat(), "price": round(r["price"], 2), "carrier": r["carrier"],
            "flight_number": r["flight_number"], "transfers": r["transfers"], "link": r["link"],
            "expected": round(float(e), 2), "vs_expected_pct": round((r["price"] / e - 1) * 100, 1),
            "predicted_drop_pct": round(drop * 100, 1), "best_buy_date": best_day.isoformat(),
            "offers": offers.get(r["depart"], []),
        })
    cheapest = min(out["fares"], key=lambda x: x["price"])
    adv = m.advise(route, dt.date.fromisoformat(cheapest["depart"]), cheapest["price"], base=base)
    out["summary"] = {
        "cheapest": cheapest, "typical_price": round(base, 2),
        "dates_found": len(out["fares"]), "advice": {k: v for k, v in adv.items() if k != "curve"},
    }
    out["airlines"] = _airline_summary(offers)
    return out


def _date_or_month(v: str, name: str) -> str:
    if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", v or ""):
        try:
            (dt.date.fromisoformat(v) if len(v) == 10 else dt.date.fromisoformat(v + "-01"))
            return v
        except ValueError:
            pass
    raise HTTPException(400, f"{name} must look like 2027-01-15 or 2027-01")


STAYS = [("Weekend", 2, 3), ("About a week", 5, 9), ("About two weeks", 12, 16), ("Longer", 17, 60)]


def _range(v: str) -> tuple[dt.date, dt.date]:
    """'2027-01-15' -> that day; '2027-01' -> the whole month (end exclusive)."""
    if len(v) == 10:
        day = dt.date.fromisoformat(v)
        return day, day + dt.timedelta(days=1)
    return ingest._month_bounds(v)


def _oneway_by_date(route: str, start: dt.date, end: dt.date) -> dict[dt.date, dict]:
    """Cheapest real one-way fare per departure date (latest snapshot), fetching the month(s) if needed."""
    months = sorted({f"{x.year:04d}-{x.month:02d}" for x in (start, end - dt.timedelta(days=1))})
    for month in months:
        if travelpayouts.enabled() and not ingest.month_is_fresh(route, month):
            try:
                ingest.fetch_route_month(route, month)
            except Exception as e:
                log.warning("one-way fetch failed %s %s: %s", route, month, e)
    f = db.fares.c
    out: dict[dt.date, dict] = {}
    with db.connect() as c:
        day = c.execute(select(func.max(f.observed)).where(and_(
            f.route == route, f.source != "synthetic", f.depart >= start, f.depart < end))).scalar()
        if day is None:
            return out
        for r in db.rows(c.execute(select(f.depart, f.price, f.carrier, f.transfers, f.link).where(and_(
                f.route == route, f.source != "synthetic", f.observed == day, f.depart >= start, f.depart < end)))):
            if r["depart"] not in out or r["price"] < out[r["depart"]]["price"]:
                out[r["depart"]] = r
    return out


def _leg(r: dict, when: dt.date) -> dict:
    return {"date": when.isoformat(), "price": round(r["price"], 2), "carrier": r["carrier"],
            "transfers": r.get("transfers"), "link": travelpayouts.with_marker(r["link"]) if r.get("link") else None}


def _combos(route: str, back_route: str, dep: tuple[dt.date, dt.date], ret: tuple[dt.date, dt.date],
            min_nights: int, max_nights: int, limit: int = 6) -> list[dict]:
    """'Mix and match': two one-way tickets (any airline each way), cheapest first."""
    out_f = _oneway_by_date(route, *dep)
    back_f = _oneway_by_date(back_route, *ret)
    pairs = []
    for a, fa in out_f.items():
        for b, fb in back_f.items():
            if min_nights <= (b - a).days <= max_nights:
                pairs.append({"depart": a.isoformat(), "return": b.isoformat(), "nights": (b - a).days,
                              "price": round(fa["price"] + fb["price"], 2), "out": _leg(fa, a), "back": _leg(fb, b),
                              "mixed": (fa["carrier"] or "?") != (fb["carrier"] or "?")})
    pairs.sort(key=lambda p: p["price"])
    return pairs[:limit]


def _return_forecast(route: str, back_route: str, trip: dict | None) -> dict | None:
    """Model call for each leg of a return trip plus the total. Legs are forecast as one-way fares."""
    if not trip:
        return None
    legs = []
    for r, key in ((route, "out"), (back_route, "back")):
        leg = trip[key]
        base = _route_base(r)
        if base is None:
            return None
        adv = model().advise(r, dt.date.fromisoformat(leg["date"]), leg["price"], base=base)
        legs.append({k: v for k, v in adv.items() if k != "curve"})
    now = sum(x["current_price"] for x in legs)
    low = sum(x["expected_low"] for x in legs)
    return {"out": legs[0], "back": legs[1], "total_now": round(now, 2), "total_expected_low": round(low, 2),
            "action": "WAIT" if any(x["action"] == "WAIT" for x in legs) else "BUY"}


@app.get("/api/search-return")
def search_return(origin: str, destination: str, depart: str, ret: str, request: Request,
                  min_nights: int | None = None, max_nights: int | None = None):
    """Real round-trip fares plus 'mix and match' pairs of one-way tickets. Dates are YYYY-MM-DD, or
    YYYY-MM for a whole month. In month mode a minimum stay applies (default 2 nights) and the best
    trip for each typical stay length is listed. Exact dates always get their exact-date result."""
    o, d = origin.strip().upper(), destination.strip().upper()
    if not (IATA.match(o) and IATA.match(d)) or o == d:
        raise HTTPException(400, "Choose two different cities or airports")
    depart, ret = _date_or_month(depart, "Departure"), _date_or_month(ret, "Return")
    if ret < depart:
        raise HTTPException(400, "The return must be after the departure")
    exact = len(depart) == 10 and len(ret) == 10
    if exact:
        lo = hi = (dt.date.fromisoformat(ret) - dt.date.fromisoformat(depart)).days
    else:
        lo = max(0, min(min_nights if min_nights is not None else 2, 60))
        hi = max(lo, min(max_nights if max_nights is not None else 60, 60))
    _rate_limit(request, "search", SEARCH_LIMIT_PER_MIN)
    route, back_route = f"{o}-{d}", f"{d}-{o}"
    ingest.register_search(route)

    def build():
        try:
            rows = travelpayouts.fetch_return(o, d, depart, ret)
        except Exception as e:
            log.warning("return search failed %s %s %s: %s", route, depart, ret, e)
            rows = []
        today = dt.date.today()
        rows = [r for r in rows if r["depart"] > today and lo <= (r["return"] - r["depart"]).days <= hi]
        for r in rows:
            r["nights"] = (r["return"] - r["depart"]).days
        iso = lambda r: {**r, "depart": r["depart"].isoformat(), "return": r["return"].isoformat()}  # noqa: E731
        best: dict[str, dict] = {}
        for r in rows:
            best.setdefault(r["carrier"] or "?", r)
        by_stay = []
        if not exact:
            for label, a, b in STAYS:
                hit = next((r for r in rows if a <= r["nights"] <= b), None)
                if hit:
                    by_stay.append({"label": label, **iso(hit)})
        nearby = False
        if exact and not rows:
            # nothing cached for exactly these dates: show the closest dates we do have, clearly labelled
            D, R = dt.date.fromisoformat(depart), dt.date.fromisoformat(ret)
            try:
                month_rows = travelpayouts.fetch_return(o, d, depart[:7], ret[:7])
            except Exception as e:
                log.warning("nearby return search failed %s: %s", route, e)
                month_rows = []
            dist = lambda r: abs((r["depart"] - D).days) + abs((r["return"] - R).days)  # noqa: E731
            rows = sorted([r for r in month_rows if r["depart"] > today and r["return"] > r["depart"] and dist(r) <= 6],
                          key=lambda r: (dist(r), r["price"]))[:10]
            for r in rows:
                r["nights"] = (r["return"] - r["depart"]).days
            nearby = bool(rows)
        try:
            combos = _combos(route, back_route, _range(depart), _range(ret), lo, hi)
            if exact and not combos:
                D, R = dt.date.fromisoformat(depart), dt.date.fromisoformat(ret)
                wide = _combos(route, back_route, (max(D - dt.timedelta(days=3), today + dt.timedelta(days=1)), D + dt.timedelta(days=4)),
                               (R - dt.timedelta(days=3), R + dt.timedelta(days=4)), max(1, lo - 3), hi + 3, limit=200)
                combos = sorted(wide, key=lambda p: (abs((dt.date.fromisoformat(p["depart"]) - D).days)
                                                     + abs((dt.date.fromisoformat(p["return"]) - R).days), p["price"]))[:6]
                nearby = nearby or bool(combos)
        except Exception as e:
            log.warning("combo search failed %s: %s", route, e)
            combos = []
        cheapest_rt = rows[0]["price"] if rows else None
        for cmb in combos:
            cmb["saving_vs_return"] = round(cheapest_rt - cmb["price"], 2) if cheapest_rt else None
        # forecast the cheapest option's legs (a mix-and-match pair has both legs as one-way fares)
        try:
            fc = _return_forecast(route, back_route, combos[0] if combos else None)
        except Exception as e:
            log.warning("return forecast failed %s: %s", route, e)
            fc = None
        return {"route": _meta_out(route, _route_meta([route]).get(route)), "depart": depart, "return": ret,
                "exact": exact, "nearby": nearby, "min_nights": lo, "max_nights": hi,
                "trips": [iso(r) for r in rows[:60]],
                "by_stay": by_stay, "combos": combos, "forecast": fc,
                "airlines": [iso(v) for v in sorted(best.values(), key=lambda x: x["price"])]}
    return cached(f"ret:{route}:{depart}:{ret}:{lo}:{hi}", build, seconds=300)


@app.get("/api/route-airlines/{route}")
def route_airlines(route: str, response: Response):
    """Airlines known to fly a route, direct or with one stop (schedule data, cached for a day)."""
    route = _check_route(route)
    response.headers["Cache-Control"] = "public, max-age=3600"
    from .sources import schedules
    return cached(f"sched:{route}", lambda: schedules.airlines_for(route[:3], route[4:]), seconds=86400)


def _offers(route: str, start: dt.date, end: dt.date) -> dict[dt.date, list[dict]]:
    """Every airline's cheapest offer per date (latest snapshot)."""
    o = db.fare_offers.c
    with db.connect() as c:
        rows = db.rows(c.execute(select(o.depart, o.carrier, o.price, o.transfers, o.flight_number, o.link)
                                 .where(and_(o.route == route, o.depart >= start, o.depart < end))
                                 .order_by(o.depart, o.price)))
    out: dict[dt.date, list[dict]] = {}
    for r in rows:
        out.setdefault(r["depart"], []).append({"carrier": r["carrier"], "price": round(r["price"], 2),
                                                 "transfers": r["transfers"], "flight_number": r["flight_number"],
                                                 "link": r["link"]})
    return out


def _airline_summary(offers: dict) -> list[dict]:
    """Each airline's cheapest fare this month on the route (cheapest airline first)."""
    best: dict[str, dict] = {}
    count: dict[str, int] = {}
    for day, lst in offers.items():
        for x in lst:
            count[x["carrier"]] = count.get(x["carrier"], 0) + 1
            if x["carrier"] not in best or x["price"] < best[x["carrier"]]["price"]:
                best[x["carrier"]] = {**x, "depart": day.isoformat()}
    return sorted(({**v, "dates": count[k]} for k, v in best.items()), key=lambda v: v["price"])


# ---- per-route data ----

@app.get("/api/history/{route}")
def history(route: str, response: Response):
    route = _check_route(route)
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"

    def build():
        f = db.fares.c
        synthetic = (f.source == "synthetic").label("synthetic")
        with db.connect() as c:
            daily = pd.DataFrame(db.rows(c.execute(
                select(f.observed, synthetic, func.min(f.price).label("low"),
                       func.avg(f.price).label("avg"), func.count().label("n"))
                .where(f.route == route).group_by(f.observed, synthetic).order_by(f.observed)
            )))
        if daily.empty:
            return []
        # Put the synthetic baseline on the same level as real fares (same calibration as the model)
        real, synth = daily[~daily["synthetic"].astype(bool)], daily[daily["synthetic"].astype(bool)]
        if len(real) and len(synth):
            factor = (real["avg"] * real["n"]).sum() / real["n"].sum() / ((synth["avg"] * synth["n"]).sum() / synth["n"].sum())
            daily.loc[daily["synthetic"].astype(bool), ["low", "avg"]] *= factor
        daily["observed"] = pd.to_datetime(daily["observed"])
        daily["w"] = daily["avg"] * daily["n"]
        wk = daily.set_index("observed").resample("W-MON", label="left", closed="left").agg(
            {"low": "min", "w": "sum", "n": "sum"}).dropna()
        wk = wk[wk["n"] > 0]
        return [{"observed": d.date().isoformat(), "low": round(r.low, 2), "avg": round(r.w / r.n, 2)}
                for d, r in wk.iterrows()]
    return cached(f"history:{route}", build)


@app.get("/api/live/{route}")
def live(route: str, response: Response, limit: int = 60):
    """Latest real fares per departure date, with change vs the previous day's snapshot."""
    route = _check_route(route)
    limit = max(1, min(limit, 200))
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"

    def build():
        f = db.fares.c
        with db.connect() as c:
            days = [r[0] for r in c.execute(
                select(f.observed).where(and_(f.route == route, f.source != "synthetic"))
                .group_by(f.observed).order_by(f.observed.desc()).limit(2))]
            if not days:
                return {"route": route, "live": False, "fares": []}
            latest = db.rows(c.execute(
                select(f.depart, f.price, f.carrier, f.flight_number, f.transfers, f.link, f.fetched_at)
                .where(and_(f.route == route, f.source != "synthetic", f.observed == days[0],
                            f.depart > dt.date.today()))
                .order_by(f.depart).limit(limit)))
            prev = {}
            if len(days) > 1:
                prev = {r["depart"]: r["price"] for r in db.rows(c.execute(
                    select(f.depart, f.price).where(and_(f.route == route, f.source != "synthetic",
                                                         f.observed == days[1]))))}
        base = _route_base(route)
        exp = model().predict_frame(pd.DataFrame(
            {"route": route, "depart": [r["depart"] for r in latest], "observed": dt.date.today()}),
            bases={route: base} if base else None) if latest else []
        out = []
        for r, e in zip(latest, exp):
            before = prev.get(r["depart"])
            out.append({
                "depart": r["depart"].isoformat(), "price": round(r["price"], 2), "carrier": r["carrier"],
                "flight_number": r["flight_number"], "transfers": r["transfers"], "link": r["link"],
                "change": round(r["price"] - before, 2) if before is not None else None,
                "expected": None if pd.isna(e) else round(float(e), 2),
            })
        fetched = max((r["fetched_at"] for r in latest if r["fetched_at"]), default=None)
        return {"route": route, "live": True, "observed": days[0].isoformat(),
                "fetched_at": _iso(fetched), "fares": out}
    return cached(f"live:{route}:{limit}", build)


@app.get("/api/forecast/{route}")
def forecast(route: str, depart: dt.date, request: Request, current_price: float | None = None):
    route = _check_route(route)
    today = dt.date.today()
    if depart <= today:
        raise HTTPException(400, "Departure must be in the future")
    if depart > today + dt.timedelta(days=365):
        raise HTTPException(400, "Departure must be within the next 12 months")
    base = _route_base(route)
    if base is None and travelpayouts.enabled():
        _rate_limit(request, "search", SEARCH_LIMIT_PER_MIN)
        try:
            ingest.fetch_route_month(route, f"{depart.year:04d}-{depart.month:02d}")
        except Exception as e:
            log.warning("forecast fetch failed %r: %s", route, e)
        base = _route_base(route)
    if base is None:
        raise HTTPException(404, f"No price data for {route} yet. Search it first.")
    if current_price is None:
        with db.connect() as c:
            current_price = ingest.latest_live_price(c, route, depart)
    return model().advise(route, depart, current_price, base=base)


# ---- discovery: deals and predicted drops ----

@app.get("/api/deals")
def deals(response: Response, limit: int = 12):
    """Real fares well below the model's expected price for that route and date."""
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    limit = max(1, min(limit, 50))

    def build():
        today = dt.date.today()
        f = db.fares.c
        with db.connect() as c:
            has_live = c.execute(select(func.count()).where(and_(
                f.source != "synthetic", f.observed >= today - dt.timedelta(days=3)))).scalar() > 0
            cond = [f.depart > today]
            cond += ([f.source != "synthetic", f.observed >= today - dt.timedelta(days=3)] if has_live
                     else [f.observed >= today - dt.timedelta(days=21)])
            df = pd.DataFrame(db.rows(c.execute(
                select(f.route, f.observed, f.depart, f.price, f.is_sale, f.source, f.carrier, f.link)
                .where(and_(*cond)))))
        if df.empty:
            return []
        extra = df.groupby("route")["price"].median().to_dict()  # bases for routes the model hasn't seen
        df["expected"] = model().predict_frame(df, bases={k: v for k, v in extra.items() if not model().base(k)})
        df = df.dropna(subset=["expected"])
        df["discount_pct"] = (1 - df["price"] / df["expected"]) * 100
        df["saving"] = df["expected"] - df["price"]
        df = df[df["discount_pct"] > 15].sort_values(["discount_pct", "saving"], ascending=False)
        # variety: best deal per route, one route per destination, at most two per origin
        df = df.drop_duplicates("route")
        df["o"], df["d"] = df["route"].str[:3], df["route"].str[4:]
        df = df.drop_duplicates("d")
        df = df[df.groupby("o").cumcount() < 2].head(limit)
        meta = _route_meta(df["route"].unique().tolist())
        return [{
            **{k: v for k, v in _meta_out(r.route, meta.get(r.route)).items() if k in ("origin_name", "dest_name")},
            "route": r.route, "observed": r.observed.isoformat(), "depart": r.depart.isoformat(),
            "price": round(r.price, 2), "expected": round(r.expected, 2), "discount_pct": round(r.discount_pct, 1),
            "saving": round(r.saving, 2), "is_sale": bool(r.is_sale), "source": r.source, "carrier": r.carrier,
            "link": r.link,
        } for r in df.itertuples()]
    return cached(f"deals:{limit}", build)


@app.get("/api/drops")
def drops(response: Response, limit: int = 12):
    """Fares the model expects to get cheaper before departure: how much, and the best day to buy."""
    response.headers["Cache-Control"] = "public, max-age=300"
    limit = max(1, min(limit, 50))

    def build():
        today = dt.date.today()
        f = db.fares.c
        with db.connect() as c:
            latest = select(f.route, func.max(f.observed).label("day")).where(
                f.source != "synthetic").group_by(f.route).subquery()
            df = pd.DataFrame(db.rows(c.execute(
                select(f.route, f.depart, f.price, f.carrier, f.link)
                .join(latest, and_(f.route == latest.c.route, f.observed == latest.c.day))
                .where(and_(f.source != "synthetic", f.depart >= today + dt.timedelta(days=7),
                            f.depart <= today + dt.timedelta(days=300))))))
        if df.empty:
            return []
        # every route with live prices (featured, watched, searched, popular), up to 12 dates each
        df = df.sort_values(["route", "depart"]).reset_index(drop=True)
        pos = df.groupby("route").cumcount()
        step = df.groupby("route")["depart"].transform("size").floordiv(12).clip(lower=1)
        df = df[(pos % step == 0) & (pos // step < 12)]
        bases = {r: _route_base(r) for r in df["route"].unique()}
        df = df[df["route"].map(bases).notna()].copy()
        if df.empty:
            return []
        outlook = model().drop_outlook([(bases[r.route], r.depart) for r in df.itertuples()])
        df["drop"] = [o[0] for o in outlook]
        df["best_day"] = [o[1] for o in outlook]
        df["vs_typical"] = df["price"] / df["route"].map(bases) - 1
        # how sure: the expected saving compared with the forecast's measured error on real fares
        ev = getattr(model(), "forecast_eval", None) or {}
        err = ev.get("mape") or model().mape_live or model().mape or 0.05
        df["confidence"] = np.where(df["drop"] >= 2 * err, "high", np.where(df["drop"] >= err, "medium", "low"))
        sig = df[df["drop"] >= max(0.03, err)].sort_values("drop", ascending=False)
        near = df[(df["drop"] > 0.005) & (df["drop"] < max(0.03, err))].sort_values("drop", ascending=False)
        # "buy now": the model sees no cheaper day ahead, and today's price is at or below the route's usual
        buy = df[(df["drop"] <= 0.005) & (df["vs_typical"] <= 0)].sort_values("vs_typical")
        picks = []
        for kind, part in (("drop", sig), ("near", near), ("buy_now", buy)):
            part = part.assign(kind=kind)
            picks.append(part)
        allp = pd.concat(picks).drop_duplicates("route")
        # variety: one route per destination and at most two per origin, so one city can't fill the list
        allp["o"], allp["d"] = allp["route"].str[:3], allp["route"].str[4:]
        allp = allp.drop_duplicates("d")
        allp = allp[allp.groupby("o").cumcount() < 2].head(limit)
        meta = _route_meta(allp["route"].tolist())
        return [{
            **_meta_out(r.route, meta.get(r.route)),
            "route": r.route, "depart": r.depart.isoformat(), "price": round(r.price, 2),
            "predicted_price": round(r.price * (1 - r.drop), 2), "drop_pct": round(r.drop * 100, 1),
            "best_buy_date": r.best_day.isoformat(), "carrier": r.carrier, "link": r.link,
            "kind": r.kind, "confidence": r.confidence if r.kind != "buy_now" else None,
            "vs_typical_pct": round(r.vs_typical * 100, 1),
        } for r in allp.itertuples()]
    return cached(f"drops:{limit}", build, seconds=300)


# ---- Price watches: private to whoever created them (browser token or emailed magic link) ----

MAX_WATCHES_PER_EMAIL = 20
MAX_CONFIRM_EMAILS_PER_DAY = 3     # stops anyone using DodoFare to flood someone else's inbox
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class WatchIn(BaseModel):
    route: str
    depart: dt.date
    currency: str = Field(default="USD", min_length=3, max_length=3)
    target: float | None = Field(default=None, gt=0, lt=1_000_000_000)        # in `currency`
    target_price: float | None = Field(default=None, gt=0, lt=1_000_000)      # legacy: USD
    modes: list[str] = Field(default_factory=lambda: ["target"], max_length=4)
    email: EmailStr | None = None
    telegram: bool = False


class WatchEdit(BaseModel):
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    target: float | None = Field(default=None, gt=0, lt=1_000_000_000)
    clear_target: bool = False
    modes: list[str] | None = Field(default=None, max_length=4)
    paused: bool | None = None


class ManageRequest(BaseModel):
    email: EmailStr


MAX_TARGET_USD = 50_000   # no one-way economy fare costs more; anything above is a typo


def _check_target(target_usd: float | None) -> None:
    if target_usd is not None and not (0.5 <= target_usd <= MAX_TARGET_USD):
        raise HTTPException(400, "That target price doesn't look right. Please check the amount and currency.")


def _clean_currency(cur: str | None) -> str:
    cur = (cur or "USD").upper()
    if not CURRENCY_RE.match(cur) or cur not in alerts.rates():
        raise HTTPException(400, "Unknown currency")
    return cur


def _clean_modes(modes: list[str] | None, has_target: bool) -> str:
    modes = [m for m in dict.fromkeys(modes or []) if m in alerts.MODES]
    if not modes:
        raise HTTPException(400, "Choose at least one alert type")
    if "target" in modes and not has_target:
        raise HTTPException(400, "Set a target price, or untick 'Target price'")
    return ",".join(modes)


def _public_watch(w: dict, live_price: float | None = None) -> dict:
    cur = w.get("currency") or "USD"
    target_local = alerts.watch_target_local(w)
    table = alerts.rates()
    return {"id": w["id"], "route": w["route"], "depart": w["depart"].isoformat(),
            "currency": cur, "target": target_local, "target_display": alerts.fmt(target_local, cur) if target_local else None,
            "target_price": w["target_price"], "modes": alerts.parse_modes(w.get("modes")), "paused": bool(w.get("paused")),
            "has_email": bool(w["email"]), "email_verified": bool(w["email_verified"]),
            "has_telegram": bool(w["telegram_chat_id"]),
            "telegram_link": alerts.telegram_link(w["id"]) if not w["telegram_chat_id"] else None,
            "alerts_sent": w["alert_count"],
            "lowest_seen_display": alerts.fmt(alerts.to_local(w["lowest_seen"], cur, table), cur) if w.get("lowest_seen") else None,
            "price_now_display": alerts.fmt(alerts.to_local(live_price, cur, table), cur) if live_price else None}


def _token_filter(tokens: list[str]):
    """Match browser manage tokens (stored hashed; plain-text from v2.0 still accepted)."""
    return or_(db.watches.c.token.in_([security.hash_token(t) for t in tokens]), db.watches.c.token.in_(tokens))


@app.post("/api/watches", status_code=201)
def create_watch(w: WatchIn, request: Request, background: BackgroundTasks):
    _rate_limit(request, "watch-create", 10)
    w.route = _check_route(w.route)
    if w.depart <= dt.date.today():
        raise HTTPException(400, "Departure must be in the future")
    if not w.email and not w.telegram:
        raise HTTPException(400, "Add an email address or choose Telegram so we can reach you")
    currency = _clean_currency(w.currency)
    target_local = w.target if w.target is not None else (
        alerts.to_local(w.target_price, currency) if w.target_price is not None else None)
    modes = _clean_modes(w.modes, target_local is not None)
    target_usd = alerts.to_usd(target_local, currency) if target_local is not None else None
    _check_target(target_usd)
    email = str(w.email).lower() if w.email else None
    send_confirm = False
    if email:
        if not notify.email_enabled():
            raise HTTPException(503, "Email alerts aren't switched on yet. Use Telegram for now.")
        day_ago = ingest._utcnow() - dt.timedelta(days=1)
        with db.connect() as c:
            W = db.watches.c
            total = c.execute(select(func.count()).where(W.email == email)).scalar()
            verified = c.execute(select(func.count()).where(and_(W.email == email, W.email_verified.is_(True)))).scalar()
            recent = c.execute(select(func.count()).where(and_(W.email == email, W.email_verified.is_(False),
                                                               W.created >= day_ago))).scalar()
        if total >= MAX_WATCHES_PER_EMAIL:
            raise HTTPException(429, "This email already has the maximum number of alerts")
        send_confirm = not verified
        if send_confirm and recent >= MAX_CONFIRM_EMAILS_PER_DAY:
            raise HTTPException(429, "Too many unconfirmed alerts for this email today. Check your inbox.")
    if w.telegram and not notify.telegram_enabled():
        raise HTTPException(503, "Telegram alerts aren't switched on yet")
    token = secrets.token_urlsafe(24)
    with db.connect() as c:
        wid = c.execute(insert(db.watches).values(
            token=security.hash_token(token), route=w.route, depart=w.depart, target_price=target_usd,
            target_local=target_local, currency=currency, modes=modes,
            email=email, email_verified=bool(email) and not send_confirm).returning(db.watches.c.id)).scalar()
        chat = alerts.linked_chat(email) if email and not send_confirm else None
        if chat:   # this address already has Telegram paired: no need to connect again
            c.execute(update(db.watches).where(db.watches.c.id == wid).values(telegram_chat_id=chat))
        row = db.rows(c.execute(select(db.watches).where(db.watches.c.id == wid)))[0]
    if send_confirm:
        background.add_task(alerts.send_confirmation, row)
    elif email:
        background.add_task(alerts.send_receipt, row)
    ingest.register_search(w.route)  # keep watched routes fresh
    tg = alerts.telegram_link(wid) if w.telegram and not chat else None
    return {"id": wid, "token": token, "route": w.route, "depart": w.depart.isoformat(), "currency": currency,
            "target": target_local, "target_display": alerts.fmt(target_local, currency) if target_local else None,
            "modes": modes.split(","), "email_confirmation_sent": send_confirm,
            "email_already_confirmed": bool(email) and not send_confirm,
            "telegram_connected": bool(chat), "telegram_link": tg,
            "telegram_qr": f"/api/qr?data={quote(tg, safe='')}" if tg else None}


def _page(title: str, message: str, status: int = 200, link: tuple[str, str] = ("/", "Back to DodoFare")) -> HTMLResponse:
    import html
    return HTMLResponse(status_code=status, content=(
        f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{html.escape(title)} · DodoFare</title><link rel="stylesheet" href="/static/styles.css">'
        f'<body><main class="notice"><p class="eyebrow">DodoFare</p><h1>{html.escape(title)}</h1>'
        f'<p>{html.escape(message)}</p><a class="btn gold" href="{html.escape(link[0])}">{html.escape(link[1])}</a></main></body>'))


@app.get("/api/watches/confirm", response_class=HTMLResponse)
def confirm_watch(w: int, s: str):
    if not security.verify("confirm", w, s):
        return _page("Link not valid", "This confirmation link is invalid or has been changed.", 400)
    with db.connect() as c:
        row = c.execute(select(db.watches.c.email).where(db.watches.c.id == w)).first()
        if row is None:
            return _page("Alert not found", "This alert was removed or the trip has already departed.", 404)
        # confirming one alert verifies the address for all of that person's alerts
        c.execute(update(db.watches).where(db.watches.c.email == row.email).values(email_verified=True))
    alerts.email_confirmed(row.email)
    return _page("Alert confirmed", "You'll only hear from us when it matters, at most once a day per trip. "
                 "Every email has a link to manage all your alerts.")


@app.get("/api/watches/unsubscribe", response_class=HTMLResponse)
def unsubscribe_page(w: int, s: str):
    if not security.verify("unsub", w, s):
        return _page("Link not valid", "This unsubscribe link is invalid.", 400)
    with db.connect() as c:
        c.execute(delete(db.watches).where(db.watches.c.id == w))
    return _page("Alert stopped", "You won't receive any more messages for this alert.")


@app.post("/api/watches/unsubscribe")
def unsubscribe_one_click(w: int, s: str):
    """RFC 8058 one-click unsubscribe (Gmail/Outlook 'Unsubscribe' button)."""
    if not security.verify("unsub", w, s):
        raise HTTPException(400, "Invalid link")
    with db.connect() as c:
        c.execute(delete(db.watches).where(db.watches.c.id == w))
    return {"ok": True}


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    """Messages to the DodoFare bot. '/start w<id>_<sig>' links a chat to an alert; '/stop' removes it."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token or not x_telegram_bot_api_secret_token or not hmac.compare_digest(
            x_telegram_bot_api_secret_token, security.telegram_secret(token)):
        raise HTTPException(403, "Forbidden")
    update_ = await request.json()
    msg = update_.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id") or "")
    text = (msg.get("text") or "").strip()
    if not chat_id or not re.fullmatch(r"-?\d{1,20}", chat_id):
        return {"ok": True}
    m = re.fullmatch(r"/start w(\d{1,10})_([0-9a-f]{32})", text)
    if m and security.verify("tg", int(m[1]), m[2]):
        w, paired_now = alerts.pair_telegram(int(m[1]), chat_id)
        reply = alerts.telegram_connected_text(w, paired_now) if w else "That alert no longer exists."
    elif text == "/stop":
        alerts.unpair_telegram(chat_id=chat_id)
        reply = "🛑 Done. You won't get any more DodoFare alerts here."
    else:
        reply = ("Hi! I'm the DodoFare bot. Set a price alert on DodoFare and tap 'Connect Telegram' "
                 "to link it here. Send /stop to stop alerts.")
    await asyncio.to_thread(notify.send_telegram, chat_id, reply)
    return {"ok": True}


@app.get("/api/alerts/config")
def alerts_config():
    """Which alert channels are switched on (so the page only offers what works), plus the public
    Travelpayouts affiliate marker so every Aviasales link on the page can carry it."""
    return {"email": notify.email_enabled(), "telegram": notify.telegram_enabled(),
            "affiliate_marker": travelpayouts.affiliate_marker(), "modes": alerts.MODE_LABELS}


@app.get("/api/qr")
def qr_code(data: str):
    """QR code (SVG) for a DodoFare Telegram connect link, so it can be scanned with a phone.
    Only our own bot's signed deep links are accepted."""
    if not re.fullmatch(r"https://t\.me/[A-Za-z0-9_]{5,32}\?start=w\d{1,10}_[0-9a-f]{32}", data):
        raise HTTPException(400, "Unsupported QR content")
    import io

    import segno
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="svg", scale=6, border=2, dark="#1a1408", light="#f3efe7")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/watches")
def list_watches(tokens: str = ""):
    """Watches for the given comma-separated manage tokens (the browser keeps them)."""
    toks = [t for t in tokens.split(",") if 10 <= len(t) <= 64][:50]
    if not toks:
        return []
    with db.connect() as c:
        ws = db.rows(c.execute(select(db.watches).where(_token_filter(toks)).order_by(db.watches.c.id.desc())))
        ids = [w["id"] for w in ws]
        al = db.rows(c.execute(select(db.alerts).where(db.alerts.c.watch_id.in_(ids))
                               .order_by(db.alerts.c.id.desc()).limit(50))) if ids else []
    return {"watches": [_public_watch(w) for w in ws],
            "alerts": [{"watch_id": a["watch_id"], "kind": a["kind"], "message": a["message"],
                        "created": _iso(a["created"])} for a in al]}


@app.delete("/api/watches/{token}", status_code=204)
def delete_watch(token: str):
    if not 10 <= len(token) <= 64:
        raise HTTPException(400, "Invalid token")
    with db.connect() as c:
        c.execute(delete(db.watches).where(_token_filter([token])))


# ---- "Manage my alerts": emailed magic link, works on any device, no sign-in ----

@app.post("/api/manage/request")
def manage_request(body: ManageRequest, request: Request, background: BackgroundTasks):
    """Email a private 24-hour link listing all alerts for this address. Always answers the same way,
    so it can't be used to find out whether an address has alerts."""
    _rate_limit(request, "manage-request", 5)
    email = str(body.email).lower()
    if notify.email_enabled() and alerts.recent_link_requests(email) < 3:
        with db.connect() as c:
            has = c.execute(select(func.count()).where(db.watches.c.email == email)).scalar()
        if has:
            background.add_task(alerts.send_manage_link, email)
    return {"ok": True, "message": "If that address has alerts, a link is on its way. Check your inbox."}


def _manage_email(x_manage_token: str | None) -> str:
    email = alerts.email_for_token(x_manage_token)
    if not email:
        raise HTTPException(401, "This link has expired. Ask for a new one.")
    return email


@app.get("/api/manage")
def manage_list(x_manage_token: str | None = Header(default=None)):
    email = _manage_email(x_manage_token)
    with db.connect() as c:
        # opening the link proves the inbox is theirs, so their alerts count as confirmed
        c.execute(update(db.watches).where(db.watches.c.email == email).values(email_verified=True))
    alerts.email_confirmed(email)
    with db.connect() as c:
        ws = db.rows(c.execute(select(db.watches).where(db.watches.c.email == email).order_by(db.watches.c.depart)))
        out = []
        for w in ws:
            out.append(_public_watch(w, ingest.latest_live_price(c, w["route"], w["depart"])))
    meta = _route_meta(list({w["route"] for w in ws}))
    for o in out:
        m = _meta_out(o["route"], meta.get(o["route"]))
        o["origin_name"], o["dest_name"] = m["origin_name"], m["dest_name"]
    masked = email[0] + "•••" + email[email.index("@"):]
    return {"email": masked, "watches": out, "modes": alerts.MODE_LABELS, "telegram": notify.telegram_enabled(),
            "telegram_connected": alerts.linked_chat(email) is not None}


@app.delete("/api/manage/telegram", status_code=204)
def manage_unlink_telegram(x_manage_token: str | None = Header(default=None)):
    """Unpair Telegram from this email: no more Telegram messages for any of its alerts."""
    alerts.unpair_telegram(email=_manage_email(x_manage_token))


def _owned_watch(c, watch_id: int, email: str) -> dict:
    rows = db.rows(c.execute(select(db.watches).where(and_(db.watches.c.id == watch_id, db.watches.c.email == email))))
    if not rows:
        raise HTTPException(404, "Alert not found")
    return rows[0]


@app.patch("/api/manage/watches/{watch_id}")
def manage_edit(watch_id: int, body: WatchEdit, x_manage_token: str | None = Header(default=None)):
    email = _manage_email(x_manage_token)
    with db.connect() as c:
        w = _owned_watch(c, watch_id, email)
        values: dict = {}
        cur = _clean_currency(body.currency) if body.currency else (w["currency"] or "USD")
        if body.currency and body.target is None and not body.clear_target and alerts.watch_target_local(w) is not None:
            # changing currency keeps the same real-world target, converted
            values["target_local"] = alerts.to_local(alerts.to_usd(alerts.watch_target_local(w), w["currency"] or "USD"), cur)
        if body.currency:
            values["currency"] = cur
        if body.target is not None:
            values["target_local"], values["target_price"] = body.target, alerts.to_usd(body.target, cur)
            _check_target(values["target_price"])
        if body.clear_target:
            values["target_local"] = values["target_price"] = None
        if body.modes is not None:
            has_target = (values.get("target_local", alerts.watch_target_local(w))) is not None
            values["modes"] = _clean_modes(body.modes, has_target)
        if body.paused is not None:
            values["paused"] = body.paused
        if values:
            c.execute(update(db.watches).where(db.watches.c.id == watch_id).values(**values))
        w = _owned_watch(c, watch_id, email)
    return _public_watch(w)


@app.delete("/api/manage/watches/{watch_id}", status_code=204)
def manage_delete(watch_id: int, x_manage_token: str | None = Header(default=None)):
    email = _manage_email(x_manage_token)
    with db.connect() as c:
        _owned_watch(c, watch_id, email)
        c.execute(delete(db.watches).where(db.watches.c.id == watch_id))


@app.post("/api/watches/check")
def check_watches(x_admin_token: str | None = Header(default=None)):
    """Evaluate every watch and fire alerts. Normally run by the refresh job; admin only."""
    _require_admin(x_admin_token)
    return ingest.check_watches(model())


@app.post("/api/refresh", status_code=202)
async def refresh():
    """Wake-up / refresh hook for the scheduler. Safe to call publicly: it runs at most once
    per refresh interval across all servers, and returns immediately."""
    last = await asyncio.to_thread(db.last_job_start, "refresh")
    asyncio.get_running_loop().run_in_executor(None, _refresh_job)
    return {"accepted": True, "last_started": _iso(last), "interval_minutes": REFRESH_MINUTES}


@app.post("/api/admin/reload-model")
def reload_model(x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"changed": _load_latest_model(), "model_id": STATE["model_id"]}


if os.path.isdir(FRONTEND):
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @app.get("/")
    def index():
        return FileResponse(os.path.join(FRONTEND, "index.html"))

    @app.get("/manage")
    def manage_page():
        return FileResponse(os.path.join(FRONTEND, "manage.html"))

    @app.get("/how")
    def how_it_works():
        return FileResponse(os.path.join(FRONTEND, "how.html"))
