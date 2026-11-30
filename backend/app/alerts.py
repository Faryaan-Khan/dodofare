# Copyright (c) 2026 Faryaan Khan
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Price alerts: the user's currency, selectable alert types, anti-spam rules, delivery and
"Manage my alerts" magic links.

Alert types (a watch can have several):
* target     - the real price is at or below the user's target (in their own currency)
* best_time  - once, when the model says prices only rise from here (best day to buy is today)
* lowest     - the lowest real price since the user started watching (needs a >= 5% fall)
* weekly     - a weekly summary of the trip's price

Anti-spam (unchanged from v2.1, applied per type):
* event alerts (target / lowest / best_time): at most one per watch per 24 h, a repeat needs a
  further >= 5% fall vs the last alert, at most 8 per watch; best_time is sent only once
* weekly summaries: at most one per 7 days (not counted towards the 8)
* at most 5 emails per address per day across all of that person's watches
* alerts only fire on a real price you can buy now, never on a forecast
"""
from __future__ import annotations

import datetime as dt
import html
import logging
import secrets

from sqlalchemy import and_, delete, func, insert, select, update

from . import db, notify, security
from .sources import rates as fx
from .sources import travelpayouts

log = logging.getLogger("skyward.alerts")

MODES = ("target", "best_time", "lowest", "weekly")
MODE_LABELS = {"target": "Target price", "best_time": "Best time to buy", "lowest": "Lowest price so far",
               "weekly": "Weekly summary"}
MAX_ALERTS_PER_WATCH = 8
MAX_EMAILS_PER_ADDRESS_PER_DAY = 5
REPEAT_DROP = 0.95
COOLDOWN = dt.timedelta(hours=24)
WEEK = dt.timedelta(days=7)
MANAGE_TTL_REQUEST = dt.timedelta(hours=24)   # link the user asks for
MANAGE_TTL_IN_ALERTS = dt.timedelta(days=7)   # link included in every alert email

SYMBOLS = {"MYR": "RM", "USD": "$", "EUR": "€", "GBP": "£", "SGD": "S$", "AUD": "A$", "NZD": "NZ$", "CAD": "C$",
           "HKD": "HK$", "JPY": "¥", "CNY": "CN¥", "INR": "₹", "IDR": "Rp", "THB": "฿", "PHP": "₱", "KRW": "₩",
           "VND": "₫", "TRY": "₺", "BRL": "R$", "MXN": "MX$", "ZAR": "R", "PKR": "Rs", "BDT": "Tk", "LKR": "Rs"}


# ---------------- currency ----------------

def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def rates() -> dict[str, float]:
    return fx.get_rates().get("rates") or {"USD": 1.0}


def to_local(usd: float, currency: str, rate_table: dict | None = None) -> float:
    return usd * float((rate_table or rates()).get(currency, 1.0) or 1.0)


def to_usd(amount_local: float, currency: str, rate_table: dict | None = None) -> float:
    return amount_local / float((rate_table or rates()).get(currency, 1.0) or 1.0)


def fmt(amount_local: float | None, currency: str) -> str:
    """'RM1,000', '$243', 'AED 900'."""
    if amount_local is None:
        return "–"
    sym = SYMBOLS.get(currency)
    return f"{sym}{amount_local:,.0f}" if sym else f"{currency} {amount_local:,.0f}"


def parse_modes(raw: str | None) -> list[str]:
    modes = [m for m in (raw or "").split(",") if m in MODES]
    return modes or ["target"]


def watch_target_local(w: dict) -> float | None:
    """Target in the watch's own currency (older watches stored only a USD target)."""
    if w.get("target_local") is not None:
        return float(w["target_local"])
    if w.get("target_price") is not None:
        return to_local(float(w["target_price"]), w.get("currency") or "USD")
    return None


# ---------------- magic links: "Manage my alerts" ----------------

def create_manage_link(email: str, ttl: dt.timedelta) -> str:
    token = secrets.token_urlsafe(32)
    now = utcnow()
    with db.connect() as c:
        c.execute(insert(db.manage_tokens), {"token_hash": security.hash_token(token), "email": email.lower(),
                                             "created": now, "expires": now + ttl})
    # the token is in the #fragment, so it never reaches server logs or other sites' referrers
    return f"{notify.public_url()}/manage#t={token}"


def email_for_token(token: str | None) -> str | None:
    if not token or not 20 <= len(token) <= 100:
        return None
    with db.connect() as c:
        row = c.execute(select(db.manage_tokens.c.email).where(and_(
            db.manage_tokens.c.token_hash == security.hash_token(token), db.manage_tokens.c.expires > utcnow()))).first()
    return row.email if row else None


def recent_link_requests(email: str, within: dt.timedelta = dt.timedelta(hours=1)) -> int:
    with db.connect() as c:
        return c.execute(select(func.count()).select_from(db.manage_tokens).where(and_(
            db.manage_tokens.c.email == email.lower(), db.manage_tokens.c.created >= utcnow() - within))).scalar()


def cleanup_tokens() -> None:
    with db.connect() as c:
        c.execute(delete(db.manage_tokens).where(db.manage_tokens.c.expires <= utcnow()))


def send_manage_link(email: str) -> bool:
    link = create_manage_link(email, MANAGE_TTL_REQUEST)
    return notify.send_email(
        email, f"Your {notify.BRAND} price alerts",
        f"Here's your private link to manage your {notify.BRAND} price alerts (valid for 24 hours): {link}\n\n"
        "If you didn't ask for this, you can ignore this email.",
        notify.email_html("Manage your price alerts",
                          ["Open the link below to see, edit, pause or delete all your price alerts, on any device.",
                           "It works for 24 hours, and you don't need an account or password."],
                          ("Manage my alerts", link), "Didn't ask for this? Ignore this email; nothing changes."))


# ---------------- telegram ----------------

def telegram_link(watch_id: int) -> str | None:
    bot = notify.bot_username()
    return f"https://t.me/{bot}?start=w{watch_id}_{security.sign('tg', watch_id)}" if bot else None


def linked_chat(email: str | None) -> str | None:
    """The Telegram chat paired with this email, if the pairing is confirmed."""
    if not email:
        return None
    with db.connect() as c:
        row = c.execute(select(db.telegram_links.c.chat_id).where(and_(
            db.telegram_links.c.email == email.lower(), db.telegram_links.c.verified.is_(True)))).first()
    return row.chat_id if row else None


def pair_telegram(watch_id: int, chat_id: str) -> tuple[dict | None, bool]:
    """Connect a chat to a watch (from the bot's /start link). If the watch has an email, the chat is
    also paired with that email: straight away if the email is confirmed, otherwise held until it is.
    Returns (watch, paired_now)."""
    W = db.watches.c
    L = db.telegram_links
    with db.connect() as c:
        rows = db.rows(c.execute(select(db.watches).where(W.id == watch_id)))
        if not rows:
            return None, False
        w = rows[0]
        c.execute(update(db.watches).where(W.id == watch_id).values(telegram_chat_id=chat_id))
        w["telegram_chat_id"] = chat_id
        if not w.get("email"):
            return w, False
        verified = bool(w.get("email_verified"))
        c.execute(delete(L).where(L.c.email == w["email"]))
        c.execute(insert(L), {"email": w["email"], "chat_id": chat_id, "verified": verified, "linked_at": utcnow()})
        if verified:   # every alert for this email now goes to this chat too
            c.execute(update(db.watches).where(W.email == w["email"]).values(telegram_chat_id=chat_id))
    return w, verified


def email_confirmed(email: str) -> None:
    """Called when someone proves they own `email`: a Telegram pairing waiting for that proof becomes active."""
    L = db.telegram_links
    with db.connect() as c:
        row = c.execute(select(L.c.chat_id).where(L.c.email == email)).first()
        if row:
            c.execute(update(L).where(L.c.email == email).values(verified=True))
            c.execute(update(db.watches).where(db.watches.c.email == email).values(telegram_chat_id=row.chat_id))


def unpair_telegram(email: str | None = None, chat_id: str | None = None) -> None:
    L, W = db.telegram_links, db.watches.c
    with db.connect() as c:
        if email:
            c.execute(delete(L).where(L.c.email == email))
            c.execute(update(db.watches).where(W.email == email).values(telegram_chat_id=None))
        if chat_id:
            c.execute(delete(L).where(L.c.chat_id == chat_id))
            c.execute(update(db.watches).where(W.telegram_chat_id == chat_id).values(telegram_chat_id=None))


def limits_text(w: dict) -> str:
    modes = parse_modes(w.get("modes"))
    parts = []
    if any(m in modes for m in ("target", "best_time", "lowest")):
        parts.append("price alerts at most once a day for this trip (a repeat needs a further 5% drop)")
    if "best_time" in modes:
        parts.append("the best-time-to-buy message only once")
    if "weekly" in modes:
        parts.append("the summary once a week")
    return "Limits: " + "; ".join(parts) + "." if parts else ""


def telegram_connected_text(w: dict, paired_now: bool) -> str:
    trip = f"{w['route'][:3]} → {w['route'][4:]} on {w['depart']:%d %b %Y}"
    lines = [f"✅ Connected to {notify.BRAND}. I'll message you about {trip}.", describe_modes(w), limits_text(w)]
    if w.get("email"):
        masked = w["email"][0] + "•••" + w["email"][w["email"].index("@"):]
        lines.append(f"This chat is now paired with {masked}: your other and future alerts for it will come here too."
                     if paired_now else
                     f"Once you confirm {masked} from the email we sent, all alerts for that address will come here too.")
    lines.append("Send /stop to stop all alerts here.")
    return "\n".join(x for x in lines if x)


# ---------------- "alert is set" receipt (address already confirmed) ----------------

def send_receipt(w: dict) -> bool:
    base = notify.public_url()
    unsub = f"{base}/api/watches/unsubscribe?w={w['id']}&s={security.sign('unsub', w['id'])}"
    trip = f"{w['route'][:3]} → {w['route'][4:]} on {w['depart']:%a %d %b %Y}"
    manage = create_manage_link(w["email"], MANAGE_TTL_IN_ALERTS)
    tg_line = ("Telegram is connected for this address, so alerts go there too." if w.get("telegram_chat_id") else "")
    lines = [f"Your alert for <b>{html.escape(trip)}</b> is set. Your address is already confirmed, so there's nothing to do.",
             html.escape(describe_modes(w)), html.escape(limits_text(w))] + ([html.escape(tg_line)] if tg_line else [])
    text = (f"Your {notify.BRAND} alert for {trip} is set.\n{describe_modes(w)}\n{limits_text(w)}\n{tg_line}\n"
            f"Manage my alerts: {manage}\nStop this alert: {unsub}")
    return notify.send_email(w["email"], f"Alert set: {w['route'][:3]} → {w['route'][4:]} on {w['depart']:%d %b}", text,
                             notify.email_html("Your price alert is set", lines, ("Manage my alerts", manage),
                                               f'<a href="{html.escape(unsub)}" style="color:#8c6d3a">Stop this alert</a>'),
                             unsub)


# ---------------- confirmation email ----------------

def send_confirmation(w: dict) -> bool:
    base = notify.public_url()
    confirm = f"{base}/api/watches/confirm?w={w['id']}&s={security.sign('confirm', w['id'])}"
    unsub = f"{base}/api/watches/unsubscribe?w={w['id']}&s={security.sign('unsub', w['id'])}"
    trip = f"{w['route'][:3]} → {w['route'][4:]} on {w['depart']:%a %d %b %Y}"
    what = describe_modes(w)
    extra = []
    tg = telegram_link(w["id"]) if notify.telegram_enabled() and not w.get("telegram_chat_id") else None
    if tg:
        extra.append(("Connect Telegram", tg))
    lines = [f"You asked {notify.BRAND} to watch <b>{html.escape(trip)}</b>.", html.escape(what),
             "Confirm and we'll only message you when it matters: never more than once a day per trip."]
    if tg:
        lines.append("Want alerts on your phone too? Tap <b>Connect Telegram</b> on your phone and press Start.")
    text = (f"Please confirm your {notify.BRAND} price alert for {trip}: {confirm}\n{what}\n"
            + (f"\nConnect Telegram on your phone: {tg}\n" if tg else "")
            + "\nIf you didn't ask for this, ignore this email.")
    return notify.send_email(w["email"], f"Confirm your {notify.BRAND} price alert", text,
                             notify.email_html("Confirm your price alert", lines, ("Confirm alert", confirm),
                                               "Didn't ask for this? Just ignore this email; nothing will be sent.",
                                               buttons=extra), unsub)


def describe_modes(w: dict) -> str:
    cur = w.get("currency") or "USD"
    parts = []
    for m in parse_modes(w.get("modes")):
        if m == "target":
            parts.append(f"price drops to {fmt(watch_target_local(w), cur)} or less" if watch_target_local(w) is not None
                         else "a new lowest price")
        elif m == "best_time":
            parts.append("our model says it's the best time to buy")
        elif m == "lowest":
            parts.append("it hits its lowest price since you started watching")
        elif m == "weekly":
            parts.append("a weekly price summary")
    return "We'll tell you when: " + "; ".join(parts) + "."


# ---------------- evaluation ----------------

def evaluate(w: dict, price_usd: float, adv: dict, today: dt.date, now: dt.datetime,
             rate_table: dict) -> tuple[str | None, bool]:
    """Decide what (if anything) to send for one watch. Returns (event_kind or None, weekly_due)."""
    modes = parse_modes(w.get("modes"))
    cur = w.get("currency") or "USD"
    price_local = to_local(price_usd, cur, rate_table)
    weekly_due = "weekly" in modes and (
        (w.get("last_weekly_at") and now - w["last_weekly_at"] >= WEEK)
        or (not w.get("last_weekly_at") and w.get("created") and now - _naive(w["created"]) >= WEEK))

    event = None
    can_event = (w.get("alert_count", 0) < MAX_ALERTS_PER_WATCH
                 and not (w.get("last_alert_at") and now - w["last_alert_at"] < COOLDOWN))
    if can_event:
        last = w.get("last_alert_price")
        further_drop = last is None or price_usd <= last * REPEAT_DROP
        target_local = watch_target_local(w)
        if "target" in modes and target_local is not None and price_local <= target_local and further_drop:
            event = "target"
        elif ("lowest" in modes or ("target" in modes and target_local is None)):
            ref = last if last is not None else w.get("baseline_price")
            if ref is not None and price_usd <= ref * REPEAT_DROP:
                event = "lowest"
        if event is None and "best_time" in modes and not w.get("best_time_sent") \
                and adv.get("action") == "BUY" and adv.get("best_buy_date") == today.isoformat():
            event = "best_time"
    return event, bool(weekly_due)


def _naive(t: dt.datetime) -> dt.datetime:
    return t.astimezone(dt.timezone.utc).replace(tzinfo=None) if t.tzinfo else t


def message(w: dict, kind: str, price_usd: float, adv: dict, rate_table: dict) -> tuple[str, str]:
    cur = w.get("currency") or "USD"
    p = fmt(to_local(price_usd, cur, rate_table), cur)
    route = f"{w['route'][:3]} → {w['route'][4:]}"
    when = f"{w['depart']:%a %d %b %Y}"
    low = fmt(to_local(adv["expected_low"], cur, rate_table), cur)
    if kind == "target":
        subject = f"✈ {route} on {w['depart']:%d %b}: now {p}"
        text = f"{route} on {when} is now {p}, at or below your target of {fmt(watch_target_local(w), cur)}."
    elif kind == "lowest":
        subject = f"✈ New low: {route} on {w['depart']:%d %b} is {p}"
        prev = w.get("last_alert_price") or w.get("baseline_price")
        text = (f"{route} on {when} is now {p}, the lowest since you started watching"
                + (f" (it was {fmt(to_local(prev, cur, rate_table), cur)})." if prev else "."))
    elif kind == "best_time":
        subject = f"✈ Best time to buy: {route} on {w['depart']:%d %b} ({p})"
        text = (f"Our model expects {route} on {when} to only get more expensive from here. "
                f"It's {p} right now.")
    else:  # weekly
        subject = f"Weekly update: {route} on {w['depart']:%d %b} is {p}"
        lowest = w.get("lowest_seen")
        text = (f"{route} on {when}: {p} today"
                + (f", lowest seen {fmt(to_local(lowest, cur, rate_table), cur)}" if lowest else "")
                + f". Model call: {adv['action']} (expected low about {low}).")
    return subject, text


def deliver(w: dict, kind: str, subject: str, text: str, book: str, manage: str | None) -> list[str]:
    """Send one alert on every channel the user confirmed. Returns the channels used."""
    base = notify.public_url()
    unsub = f"{base}/api/watches/unsubscribe?w={w['id']}&s={security.sign('unsub', w['id'])}"
    sent = []
    if w.get("email") and w.get("email_verified"):
        e = html.escape
        footer = (f'You get this because you set a price alert on {notify.BRAND}. '
                  + (f'<a href="{e(manage)}" style="color:#8c6d3a">Manage my alerts</a> · ' if manage else "")
                  + f'<a href="{e(unsub)}" style="color:#8c6d3a">Stop this alert</a>.')
        buttons = [("Manage my alerts", manage)] if manage else []
        body = notify.email_html(subject, [e(text)], ("View & book this flight", book), footer, buttons=buttons)
        plain = f"{text}\n\nBook: {book}\n" + (f"Manage my alerts: {manage}\n" if manage else "") + f"Stop this alert: {unsub}"
        if notify.send_email(w["email"], subject, plain, body, unsub):
            sent.append("email")
    if w.get("telegram_chat_id"):
        buttons = [("View & book", book), ("Stop this alert", unsub)]
        if notify.send_telegram(w["telegram_chat_id"], f"<b>{html.escape(subject)}</b>\n{html.escape(text)}", buttons):
            sent.append("telegram")
    return sent


def check_watches(model, today: dt.date | None = None, deliver_fn=None) -> list[dict]:
    """Evaluate every active watch against the latest REAL price and send what's due."""
    from .ingest import latest_live_fare  # avoid a circular import at module load
    deliver_fn = deliver_fn or deliver
    today = today or dt.date.today()
    now = utcnow()
    W = db.watches.c
    fired: list[dict] = []
    table = rates()
    with db.connect() as c:
        c.execute(delete(db.watches).where(W.depart <= today))  # trips in the past: clean up
        sent_today: dict[str, int] = dict(c.execute(
            select(W.email, func.count()).select_from(db.alerts.join(db.watches, db.alerts.c.watch_id == W.id))
            .where(and_(db.alerts.c.created >= now - dt.timedelta(days=1), W.email.is_not(None)))
            .group_by(W.email)).all())
        watches = db.rows(c.execute(select(db.watches).where(W.paused.is_(False))))
    manage_links: dict[str, str] = {}
    for w in watches:
        if not ((w["email"] and w["email_verified"]) or w["telegram_chat_id"]):
            continue
        with db.connect() as c:
            fare = latest_live_fare(c, w["route"], w["depart"])
        if not fare:
            continue  # never alert on a forecast, only on a price you can actually buy
        price = fare["price"]
        # bookkeeping for "lowest so far"
        upd = {}
        if w["baseline_price"] is None:
            upd["baseline_price"] = price
        if w["lowest_seen"] is None or price < w["lowest_seen"]:
            upd["lowest_seen"] = price
        if upd:
            with db.connect() as c:
                c.execute(update(db.watches).where(W.id == w["id"]).values(**upd))
            w.update(upd)  # first sighting sets the baseline, so it can't trigger "lowest" by itself
        try:
            adv = model.advise(w["route"], w["depart"], price, today=today)
        except ValueError:
            continue
        event, weekly_due = evaluate(w, price, adv, today, now, table)
        for kind in [k for k in (event, "weekly" if weekly_due else None) if k]:
            if w["email"] and w["email_verified"] and sent_today.get(w["email"], 0) >= MAX_EMAILS_PER_ADDRESS_PER_DAY:
                continue
            book = travelpayouts.with_marker(fare.get("link")) or (
                f"{notify.public_url()}/?from={w['route'][:3]}&to={w['route'][4:]}&month={w['depart']:%Y-%m}")
            manage = None
            if w["email"] and w["email_verified"]:
                manage = manage_links.get(w["email"]) or create_manage_link(w["email"], MANAGE_TTL_IN_ALERTS)
                manage_links[w["email"]] = manage
            subject, text = message(w, kind, price, adv, table)
            channels = deliver_fn(w, kind, subject, text, book, manage)
            values = ({"last_weekly_at": now} if kind == "weekly" else
                      {"last_alert_price": price, "last_alert_at": now, "alert_count": W.alert_count + 1,
                       **({"best_time_sent": True} if kind == "best_time" else {})})
            with db.connect() as c:
                c.execute(insert(db.alerts), {"watch_id": w["id"], "kind": kind, "message": text[:1000]})
                c.execute(update(db.watches).where(W.id == w["id"]).values(**values))
            if w["email"]:
                sent_today[w["email"]] = sent_today.get(w["email"], 0) + 1
            fired.append({"watch_id": w["id"], "kind": kind, "message": text, "channels": channels,
                          "currency": w["currency"]})
    cleanup_tokens()
    return fired
