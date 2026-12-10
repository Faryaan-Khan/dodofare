# Changelog

All notable changes to DodoFare (called Skyward up to v2.2.1). Versions follow [semantic versioning](https://semver.org).

## [2.6.1] - 2026-12-11

### Fixed (phones only)
- Date and month boxes (search dates, the alert's departure date) no longer stick out past the right edge of their card on iPhones.
- The day/night button now shows a proper moon (and sun) on iPhones instead of a small dot.

## [2.6.0] - 2026-12-06

### Added
- **A proper phone layout** (screens 760px wide and narrower). Same charcoal-and-gold look, laid out for one thumb:
  - a slim top bar with the logo, currency and the day/night switch (the "Dashboard" button is gone on phones);
  - an app-style tab bar at the bottom: Search, Fares, Drops, Deals, Alerts and Guide;
  - From and To stacked full width with the swap button between them;
  - fares, airlines and return trips shown as tidy cards instead of tables that ran off the screen;
  - the Compare menus open as a bottom sheet you can tap away;
  - long lists show the first few with a "Show all" button;
  - the booking-site buttons scroll sideways in one row.
- The 3D earth no longer traps your thumb: swipe up or down to scroll the page, sideways to spin it.

### Changed
- Text boxes use 16px text on phones, so iPhones no longer zoom in when you tap them.
- Bigger tap targets, no sticky hover effects on touch screens, and safe-area padding for phones with a notch.
- The laptop and desktop layout is unchanged (checked element by element at 770 to 1440px wide).

## [2.5.1] - 2026-12-01

### Security
- Rate limits now use the real client IP set by Cloudflare, so they can't be dodged with a fake `X-Forwarded-For` header.
- The app refuses to start in production without its own signing key.
- User-supplied values are quoted in logs (no forged log lines).
- Dependabot alerts and automatic security updates switched on; full git history scanned for leaked keys (none).

### Changed
- **Leak-free forecast check**: the published forecast error now comes from a model trained only on data seen before a
  cut-off day, tested on real fares seen after it. How far to trust the model's predicted moves is learned the same way.
- **Daily clean-up** keeps the free database small: fare history older than ~13 months, alert logs older than 6
  months, past airline offers and expired links are removed; the database size is logged.
## [2.5.0] - 2026-11-30

### Added
- **Return trips, properly**:
  - a stay-length picker for whole-month searches (default 2+ nights, no more same-day "returns");
  - the best trip for each stay (weekend, about a week, about two weeks, longer);
  - exact dates always show the fares for exactly those dates, even if they aren't cheap; if none are cached yet,
    the closest dates (within a few days) are shown and clearly labelled.
- **Mix and match**: two one-way tickets, possibly on different airlines (e.g. out on AirAsia, back on Batik Air),
  when that's cheaper than a return ticket, with a booking link for each leg and the saving shown.
- **Model call for return trips**: BUY/WAIT for each leg plus the total now and the expected low.
- **Telegram paired with your email**: connect once; after the email is confirmed, every current and future alert
  for that address also goes to Telegram. If you connect before confirming, the pairing waits for the confirmation.
  The Manage page shows "Telegram connected" with a Disconnect button.
- **"Alert set" receipt email** when your address is already confirmed (instead of silence).

### Changed
- **Predicted drops is never empty while live prices exist**: drops with a confidence label (based on the forecast's
  measured error), then "closest to a drop", then "best time to buy" picks; the scan covers every live route and
  dates 1–43 weeks out.
- The Telegram "Connected" message lists every alert type you chose and the real limits.
- The airport card on the globe closes when you click elsewhere, press Esc or drag the globe.
- How it works and the requirements (FR-12, FR-30, FR-32 to FR-36) are updated.
## [2.4.1] - 2026-11-30

### Changed
- **Forecasts start from today's real price.** The model only moves a forecast when it predicts a clear change, and
  only by as much as its track record on real fares supports (tuned on earlier checks, scored on later ones it never saw).
  When it can't beat "the price won't change", it falls back to exactly that instead of guessing.
- **Both numbers shown honestly**: the dashboard and How it works show the forecast's error next to the
  "price stays the same" guess.
## [2.4.0] - 2026-11-30

### Added
- **Return trips** (one-way stays): real round-trip fares for whole months or exact dates, with booking links for every site.
- **Exact-date search** alongside whole-month search.
- **Airlines known to fly a route**, direct or with one stop (e.g. Emirates via Dubai, Qatar via Doha), from schedule
  data, filtered to active airlines; plus a "Check price" link for each.
- **Honest forecast error**, shown as a percentage: measured on real fares only, plus a backtest of the actual job
  (forecasting a real fare a few days ahead from its current price) against a naive baseline.
- **Engineering docs** under `docs/engineering`: SRS (FR/NFR, MoSCoW), use cases, C4-style and sequence diagrams,
  ER and state diagrams, ADRs, test plan with traceability, risks.

### Changed
- The model gives real fares more weight than the baseline history, and a route's typical price now comes from its real fares.
- Number inputs accept digits only (no "-", "+", "e" or pasted junk), with themed gold steppers; the server rejects
  targets of 0 or below and absurd values.
- The month picker is wider so the year always shows.
- Sidebar: the item you click stays highlighted (scroll tracking only takes over when you scroll).
- Copy now matches reality: watched and busy routes are checked about every 2 minutes.
- Dependencies updated (pandas 3, numpy 2.5, pytest 9, pydantic 2.14, psycopg 3.3, uvicorn 0.54, CI actions).
- New DodoFare screenshots; older Skyward screenshots kept as history.
- The GitHub repository is now Faryaan-Khan/dodofare (old skyward links redirect).

## [2.3.0] - 2026-11-30

### Added
- **Manage my alerts, no sign-in**: enter your email at `/manage` to get a private, expiring link (24 h; 7 days
  when included in alert emails) that lists all of that address's alerts on any device or browser, where you
  can edit the target and currency, change alert types, pause or delete. Opening the link also confirms the
  address. Only a hash of each link token is stored, and the token travels in the URL fragment so it never
  reaches server logs. Requests always get the same answer, so they can't reveal whether an address has alerts.
- **Alert types per watch**: target price; ML "best time to buy" (sent once, when the model says prices only
  rise from here); "lowest price so far" since you started watching; weekly summary. The existing anti-spam
  limits apply per type (1 event alert per watch per day, repeats only after a further 5% drop, 8 per watch,
  5 emails per address per day; weekly summaries at most once a week).
- **Your currency, everywhere**: the target is stored in the currency you chose (RM1,000 stays RM1,000 instead
  of showing as 243 USD) and alert emails, Telegram messages and the manage page all use it.
- **Easier Telegram linking**: a QR code of the bot link on the site (scan with your phone), and a
  "Connect Telegram" button in the confirmation email.

### Changed
- **Rebrand: Skyward is now DodoFare** across the site, emails, Telegram bot replies and docs.
- Emails show "DodoFare" as the sender name; the SMTP envelope uses the bare address so relays such as
  Brevo accept it (an `SMTP_FROM` given as `Name <address>` is also handled).

## [2.2.0] - 2026-11-28

### Added
- **Compare airlines**: every airline found on a route this month, cheapest first, with its exact fare link
  and the airline's own website; each date's "Compare" menu lists that day's airlines. Direct flights are
  fetched too, so full-service and low-cost carriers appear side by side (e.g. 11 airlines London → New York).
- **How it works** page (`/how`) with simple animated steps, where prices come from, the forecast in plain
  words, privacy, and FAQs. It has its own link in the sidebar.
- Airline directory of 180+ airlines (Air Mauritius, Malaysia Airlines, Firefly, Fiji Airways, Air Seychelles…).

### Changed
- Live prices are faster: active routes (featured, watched, searched in the last 2 hours) refresh about every
  2 minutes; the open page re-checks every minute. Full refresh + model retraining stays every 15 minutes.
- Deals now have variety: best deal per route, one per destination, at most two per origin.
- Background auto-refreshes don't count as searches (keeps "Popular this week" honest).

## [2.1.0] - 2026-11-28

### Added
- Realistic interactive 3D earth (NASA imagery, night lights in dark mode): drag to spin, scroll/pinch to
  zoom, tap any of ~3,700 airports to set it as origin or destination.
- Weekly "Popular this week" routes: Skyward users' searches in the last 7 days combined with worldwide
  demand from 15 global hubs.
- More places to book: Trip.com, Booking.com and Cheapflights, plus the operating airline's own site.
- Real price alerts by email (double opt-in) and Telegram (one-tap connect), with anti-spam rules:
  real prices only, at most one per trip per day, a further 5% drop needed to repeat, 8 per trip max,
  5 emails per address per day, one-click unsubscribe in every message.
- Security: Content-Security-Policy, HSTS and other headers, per-visitor rate limits on all API routes,
  request size cap, hashed manage tokens, signed links, Subresource Integrity, CodeQL, pip-audit, Dependabot.

### Changed
- Softer, low-glare day palette; smoother day/night switch (no competing animations, charts recoloured in place).
- Every real fare figure (cheapest price, fares table, deals) links to that exact offer; predictions stay in-app.
- Deals sorted by biggest saving, showing the amount saved.
- Airline names instead of codes.
- The developer API page is no longer linked or public.

## [2.0.0] - 2026-11-28

### Added
- Worldwide search: any city or airport pair, with autocomplete for every IATA code.
- Compare & book links for every date: Aviasales, Google Flights, Skyscanner, Kayak, Expedia, Momondo.
- Prices in 160+ currencies with daily exchange rates (choice remembered per browser).
- Predicted price drops: fares the model expects to fall, by how much, and the best day to buy.
- Routes people search are tracked automatically and refreshed every 15 minutes (up to 40).
- Redesigned dashboard: dark charcoal and gold, animated great-circle flight path on a globe, day mode
  with a morphing sun/moon toggle and circular page cross-fade, mobile layout.
- Version shown in the app and the API (`/api/health`).

### Changed
- The forecasting model now learns price *relative to each route's typical fare*, so one model
  forecasts any route in the world (slightly more accurate on the same data: MAE 19.06 vs 19.65).
- Search endpoints are rate-limited per visitor to protect the free fare API quota.
- Deploys only happen after tests pass (GitHub Actions → Render deploy hook).

### Fixed
- Models saved by v1 are detected and retrained automatically on first start.

## [1.0.0] - 2026-11-27

First live version: live fares for 8 routes every 15 minutes, BUY/WAIT forecasts calibrated to real
prices, deals, private email/Telegram alerts, Postgres-backed scalable setup, CI.
