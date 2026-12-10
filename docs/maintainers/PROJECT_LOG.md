# DodoFare: project log and handover

This file is the starting point for whoever continues the work on DodoFare, whether that's the owner or an assistant in a
new session. It records what exists, how it runs, the rules the owner set, and what has happened release by release.
Read it, then `CHANGELOG.md`, then `docs/engineering/` before changing anything.

- **Live site:** https://skyward-tv5y.onrender.com (the Render URL kept its old name; a custom domain is planned, see
  `TASK-private-repo-and-domain.md`)
- **Repository:** https://github.com/Faryaan-Khan/dodofare (public; renamed from `skyward` in v2.4.0; old links redirect)
- **Owner and only author:** Faryaan Khan
- **Releases:** https://github.com/Faryaan-Khan/dodofare/releases (v1.0.0 to v2.5.1)

## 1. Rules the owner set (always follow)
1. **No AI attribution anywhere.** No `Co-Authored-By`, session links or "Generated with ..." lines in commits, PRs,
   releases, docs or the site. The owner is the only author.
2. **Push only after the full test suite passes locally.** CI must then pass; deploys only happen after CI.
3. **Never type or paste secrets** (API tokens, passwords, connection strings) into websites or files. The owner pastes
   secrets into Render, GitHub or other dashboards themselves.
4. **Don't reveal how to copy the model**: no hyperparameters, thresholds, weights or feature recipes in docs, the site or
   release notes. Explain it like you would to a smart, curious customer.
5. **Keep history authentic.** Releases up to v2.2.1 are "Skyward" and keep their original notes and screenshots
   (`docs/screenshot*.png`). Never rewrite old releases.
6. **Be honest about numbers**, above all the forecast error. If the model doesn't beat a simple baseline, say so.
7. **Version every user-visible change** (semantic versioning), update `CHANGELOG.md`, tag, and publish a GitHub
   release with plain-language notes.
8. The owner is not a strong software engineer, so explain changes in plain language.

## 2. What DodoFare does
Worldwide flight-price search with live fares, machine-learning forecasts (BUY / WAIT, best day to buy, predicted
drops), deals, a 3D globe, prices in 160+ currencies, and price alerts by email and Telegram. There's a "How it works"
page (`/how`) and a "Manage my alerts" page (`/manage`, magic link, no account).

## 3. How it is built
| Part | What | Where |
| --- | --- | --- |
| Backend | FastAPI + Uvicorn, SQLAlchemy Core | `backend/app/` |
| Database | Postgres on Neon (free 0.5 GB) in production; SQLite locally | `db.py` (tables + additive auto-migrations) |
| Prices | Travelpayouts / Aviasales Data API (cached real fares, affiliate links) | `sources/travelpayouts.py` |
| Airline routes | Travelpayouts routes.json (who flies a route, direct or one stop) | `sources/schedules.py` |
| Exchange rates | daily rates | `sources/rates.py` |
| Model | gradient-boosted trees on price relative to each route's typical fare | `model.py` |
| Jobs | in-process: quick refresh about every 2 min (busy/watched routes); full refresh + retrain + alerts every 15 min; daily clean-up; weekly "popular" | `ingest.py`, `main.py` (`_auto_refresh`), DB `job_lock` |
| Alerts | target / best time / lowest so far / weekly; anti-spam limits; double opt-in; magic links; Telegram pairing | `alerts.py`, `notify.py` |
| Frontend | plain HTML/CSS/JS, Chart.js, globe.gl (with SRI) | `frontend/` |
| Tests | pytest, about 30 end-to-end tests | `tests/test_api.py` |
| Docs | SRS (FR/NFR, MoSCoW), use cases, C4 / sequence / ER / state diagrams, ADRs, test plan, risks | `docs/engineering/` |

### Hosting and services (all free tiers)
- **Render** web service "skyward" (Python 3.12, `rootDir: backend`), with auto-deploy off. Deploys come from
  `.github/workflows/deploy.yml` (a Render deploy hook, run after CI passes). Cloudflare sits in front of Render.
- **Neon** Postgres (`DATABASE_URL`).
- **Brevo** SMTP for email. The `From` header shows "DodoFare"; the envelope uses the bare address.
- **Telegram bot** (webhook with a secret header).
- **cron-job.org** pings `/api/health` every 10 minutes to keep the free instance awake. `refresh.yml` in GitHub
  Actions is a backup ping every 15 minutes.
- **GitHub:** CI (tests + pip-audit), CodeQL, Dependabot (version updates, security alerts, automatic security fixes),
  secret scanning + push protection.

### Environment variables (names only; values live in Render)
`DATABASE_URL`, `TRAVELPAYOUTS_TOKEN`, `TRAVELPAYOUTS_MARKER`, `SECRET_KEY` (required in production), `ADMIN_TOKEN`,
`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `TELEGRAM_BOT_TOKEN`, `PUBLIC_URL` (if set),
`WEB_CONCURRENCY`, `ENABLE_DOCS` (keep off). GitHub secret: the Render deploy hook URL.

## 4. How to work on it (Windows, PowerShell)
```powershell
cd "C:\Users\Faryaan Khan\Documents\skyward"
.\.venv\Scripts\python -m pip install -r requirements.txt
cd backend; ..\.venv\Scripts\python -m pytest ../tests -q      # must pass before any push
..\.venv\Scripts\python -m uvicorn app.main:app --reload        # local site on SQLite + demo data
```
**Release routine:**
1. Bump `backend/app/__init__.py` `__version__` and the `?v=` cache strings in `frontend/*.html`.
2. Add a `CHANGELOG.md` entry.
3. Run the tests.
4. Commit and push to `main`, then wait for CI to pass and the deploy to finish.
5. Check `/api/health` shows the new version.
6. `git tag -a vX.Y.Z`, push the tag, then `gh release create vX.Y.Z --verify-tag`.

Checks after a deploy:
- `/api/status` shows `version`, `last_updated` (should be minutes old), `model_trained_at`, `rows_by_source` and
  `forecast_eval`, the honest held-out backtest against the "price stays the same" baseline.
- Render logs: search for `WARNING`, `retrained`, `retention`.

## 5. Release history (short)
| Version | Date | Highlights |
| --- | --- | --- |
| 1.0.0 | 2026-11-27 | First live version (Skyward): 8 routes, live fares, BUY/WAIT, alerts, Postgres, CI |
| 2.0.0 | 2026-11-27 | Worldwide search, 160+ currencies, luxury dark/gold redesign, day/night toggle |
| 2.1.0 | 2026-11-27 | Realistic 3D earth, weekly popular routes, more booking sites, real email/Telegram alerts, security hardening |
| 2.2.0 | 2026-11-27 | Compare airlines, How it works page, 180+ airline directory, 2-minute refresh for busy routes, varied deals |
| 2.2.1 | 2026-11-28 | "For the curious" deep-dive section (no recipe revealed) |
| 2.3.0 | 2026-11-29 | **Rebrand to DodoFare**; alert types; targets in the user's currency; magic-link Manage page; Telegram QR |
| 2.4.0 | 2026-11-29 | Return trips, exact dates, airlines known to fly a route, honest error %, engineering docs, Dependabot merges, repo renamed |
| 2.4.1 | 2026-11-29 | Forecasts start from today's real price; dashboard shows the error next to the no-change baseline |
| 2.5.0 | 2026-11-30 | Stay length, best per stay, exact-date results with nearest-date fallback, mix-and-match one-ways, two-leg model call; Telegram paired with email; "alert set" receipt; drops panel never empty; globe popup closes on outside click |
| 2.5.1 | 2026-11-30 | Security review: rate-limit bypass via fake `X-Forwarded-For` fixed; production key guard; leak-free held-out backtest; daily DB clean-up; Dependabot alerts on |
| 2.6.0 | 2026-12-06 | Phone layout: top bar with currency + day/night, bottom tab bar, card rows instead of tables, bottom-sheet Compare menus, "Show all" for long lists, globe no longer traps scrolling; desktop unchanged |
| 2.6.1 | 2026-12-11 | Phones: date/month boxes stay inside their cards on iPhone; day/night button shows a moon instead of a dot on iPhone |

## 6. Honest state of the model (2026-11-30)
- It trains on real fares (about 7k after 4 days, growing daily) plus a synthetic baseline history used only for long-term
  shape (holidays, booking curve). Real fares carry more weight, and route levels come from real fares only.
- **Held-out result** (trained before a cut-off day, tested on later real fares): forecast ±2.59% (~$5.87) vs "price
  stays the same" ±2.55% (~$5.84). They're level, so for short-term moves the model doesn't yet beat the naive guess
  and mostly follows today's price. It should improve as weeks of real history build up. Long-range "best day to
  buy" calls can't be validated until several weeks of data exist.
- The owner's goal: error around $5 / RM20.
- Ideas when there's more data: weight synthetic rows down further, add route-specific features from real history,
  and check accuracy separately by how far ahead the departure is.

## 7. Backlog (owner's wishes, newest first)
1. **More airlines and booking sites alongside Aviasales.** Ideas: Kiwi.com (Tequila API), Skyscanner / Kayak /
   Trip.com affiliate programmes (need approval), airline APIs, Google Flights links (links only). Check each
   provider's terms before showing their prices.
2. **Go private when DodoFare starts earning, and buy a custom domain**: see `TASK-private-repo-and-domain.md`.
3. Multi-city itineraries (FR-27), business/first class (FR-28), multiple passengers (FR-29).
4. Monetisation: Travelpayouts affiliate marker is already on Aviasales links. Read their terms before any paywall.

## 8. Useful facts and gotchas
- Render free instances sleep without traffic, so cron-job.org keeps it awake. The first request after a sleep can take ~50 s.
- Travelpayouts data is cached real fares from searches, so exact dates may have no fare yet. The site then shows the
  closest dates and the booking-site buttons, which search live.
- Brevo: an `SMTP_FROM` like `Name <address>` is supported; the SMTP envelope must be the bare address (fixed in v2.3).
- Emails can land in Gmail's Promotions tab.
- The rate limiter keys on Cloudflare's `CF-Connecting-IP` (`/api/health` returns `X-RateLimit-Source: cf` on the live site).
- Signed links (confirm / unsubscribe / Telegram) use `SECRET_KEY`; changing it invalidates old links.
- Never re-enable `/docs` in production; admin routes need `X-Admin-Token`.
- Phone styles live in one block at the end of `frontend/styles.css` (`max-width: 760px`) plus `frontend/mobile.js`.
  Keep phone changes inside that block so the desktop layout stays exactly as it is.
