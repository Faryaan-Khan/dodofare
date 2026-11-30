# Security

## Reporting a vulnerability
Please report security issues privately through GitHub's
[security advisories](https://github.com/Faryaan-Khan/dodofare/security/advisories/new)
rather than a public issue. I aim to respond within a few days.

## How DodoFare is protected
| Area | Protection |
| --- | --- |
| Browser | Strict Content-Security-Policy (no inline scripts, only this site + jsDelivr), HSTS, `X-Frame-Options: DENY`, no-sniff, strict referrer, locked-down Permissions-Policy, Subresource Integrity on CDN scripts |
| Cross-site scripting | All user and API text is escaped before display; only `https://` links are rendered |
| Abuse / DoS | Traffic passes through Cloudflare's network in front of Render (absorbs network-level floods and blocks obvious attack patterns); per-visitor rate limits on every API route (stricter for searches and alert sign-ups) keyed on the real client IP set by Cloudflare, so fake `X-Forwarded-For` headers can't dodge them; 16 KB request body cap; cached responses |
| Database | SQLAlchemy parameterised queries only (no string-built SQL); Postgres over TLS |
| Price alerts | Double opt-in for email, signed one-purpose links (confirm / unsubscribe / Telegram connect), one-click unsubscribe, manage tokens stored as SHA-256 hashes, per-address daily caps |
| Manage links | "Manage my alerts" magic links are random, expire (24 h / 7 days), are stored only as SHA-256 hashes, travel in the URL fragment (never sent to the server or logs), and can only touch alerts belonging to that email; requests are rate-limited and give the same answer whether or not an address has alerts |
| Telegram | Webhook only accepts requests carrying Telegram's secret header; QR codes are generated only for our own signed bot links |
| Secrets | Only in environment variables on Render / GitHub, never in the repo (the full git history is scanned; GitHub secret scanning and push protection are on). The app refuses to run in production without its own signing key. Admin endpoints need a constant-time-compared token |
| Supply chain | Dependabot alerts and security updates, `pip-audit` on every push, CodeQL code scanning, deploys only after tests pass |
| Data | Daily clean-up keeps the database small (fare history older than ~13 months, old alert logs, expired links); user-supplied values are quoted in logs so they can't forge log lines |
| Privacy | No accounts and no tracking; alerts are tied to a private token kept in your own browser; email addresses are never returned by the API |

## Latest security review (2026-12-01)
Checked against the live site and the code:
- **Leaked keys**: the whole git history (58 commits) was scanned for database URLs, API tokens, bot tokens, SMTP keys,
  cloud keys and private keys. Only placeholders (`user:password@...`) were found. GitHub secret scanning reports no alerts.
- **Common web attacks**: SQL injection, path traversal, cross-site scripting, oversized bodies, cross-origin requests,
  unsupported methods, forged links, admin endpoints without a token, and the Telegram webhook without its secret
  were all refused. API docs are off in production.
- **Rate-limit bypass (fixed)**: limits could be dodged by sending a fake `X-Forwarded-For` header; they now use the
  client IP set by Cloudflare.
- **DDoS, honestly**: Cloudflare in front of Render absorbs large network floods, and the app limits each visitor.
  A determined application-level flood from many IPs could still exhaust the free plan. Upgrades if that ever matters:
  a custom domain on your own Cloudflare account (rate-limiting rules, "under attack" mode), and a paid Render plan.