# Copyright (c) 2026 Faryaan Khan
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Which airlines are known to fly a route (direct or with one stop), from Travelpayouts' public
route schedule data (no token). Used to list airlines beyond the ones with a cached price right now.

The dataset is a schedule snapshot and can include old routes, so results are labelled as such in the
UI and filtered there to airlines in DodoFare's directory. It's loaded on first use and cached for a
day in a compact form (about 65k routes).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict

import httpx

from . import travelpayouts

log = logging.getLogger("skyward.schedules")
ROUTES = "https://api.travelpayouts.com/data/routes.json"
TTL = 86400
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "out": None, "city": None}


def _load(fetch_routes=None, fetch_airports=None) -> None:
    routes = fetch_routes() if fetch_routes else httpx.get(ROUTES, timeout=120).json()
    out: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))   # dep -> arr -> airlines
    for r in routes:
        a, dep, arr = r.get("airline_iata"), r.get("departure_airport_iata"), r.get("arrival_airport_iata")
        if a and dep and arr and not r.get("codeshare") and not r.get("transfers"):
            out[dep][arr].add(a)
    city: dict[str, set[str]] = defaultdict(set)                                     # city/airport -> airports
    for ap in (fetch_airports() if fetch_airports else travelpayouts.airports()):
        city[ap["code"]].add(ap["code"])
        if ap.get("city_code"):
            city[ap["city_code"]].add(ap["code"])
    _cache.update(at=time.monotonic(), out={k: dict(v) for k, v in out.items()}, city=dict(city))


def _ensure(**kw) -> bool:
    with _lock:
        if _cache["out"] is None or time.monotonic() - _cache["at"] > TTL:
            try:
                _load(**kw)
            except Exception as e:
                log.warning("route schedule load failed: %s", e)
                return _cache["out"] is not None
    return True


def airlines_for(origin: str, dest: str, max_hubs: int = 3, **kw) -> list[dict]:
    """[{carrier, direct, via: [hub airports]}] for airlines known to fly origin -> dest."""
    if not _ensure(**kw):
        return []
    out_map, city = _cache["out"], _cache["city"]
    origins, dests = city.get(origin, {origin}), city.get(dest, {dest})
    direct: set[str] = set()
    via: dict[str, set[str]] = defaultdict(set)
    for o in origins:
        for arr, airlines in out_map.get(o, {}).items():
            if arr in dests:
                direct |= airlines
                continue
            if arr in origins:
                continue
            onward = out_map.get(arr, {})
            for d in dests:
                same = airlines & onward.get(d, set())
                for a in same:
                    via[a].add(arr)
    result = [{"carrier": a, "direct": True, "via": []} for a in sorted(direct)]
    result += [{"carrier": a, "direct": False, "via": sorted(h)[:max_hubs]} for a, h in sorted(via.items()) if a not in direct]
    return result
