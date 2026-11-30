# Task (for later): custom domain, Cloudflare, and going private when DodoFare earns money

**Status:** not started; waiting for the owner to say go.
**Read first:** `PROJECT_LOG.md` (rules: no AI attribution, owner pastes all secrets and payments, test before push).

## Part A: buy a domain and put Cloudflare in front (can be done any time)
**Why:** a proper address (e.g. `dodofare.app` or `dodofare.com`) instead of `skyward-tv5y.onrender.com`, plus
protection against traffic floods (DDoS) and per-path rate-limit rules from your own Cloudflare account.

Steps. The owner does the buying and paying; the assistant guides and does the rest.
1. **Check names and prices** (about $10–15 a year). Cloudflare Registrar sells at cost; Namecheap and Porkbun are
   alternatives. The owner buys it: payment details are never entered by the assistant.
2. **Add the domain to a free Cloudflare account** (if bought elsewhere, switch the nameservers to Cloudflare).
3. **Render → service → Settings → Custom Domains**: add `dodofare.app` and `www.dodofare.app`, then create the DNS
   records Render shows (CNAME to `skyward-tv5y.onrender.com`). SSL is automatic.
4. **Cloudflare settings:**
   - SSL mode "Full (strict)".
   - "Always use HTTPS".
   - A rate-limiting rule for `/api/*`.
   - Bot Fight Mode.
   - Know where "Under Attack" mode is for emergencies.
5. **App changes** (a small release, e.g. v2.5.2):
   - Set `PUBLIC_URL=https://dodofare.app` in Render, so links in emails and Telegram use the new domain.
   - Update the README, SECURITY.md, the site footer and `docs/` links.
   - Update the cron-job.org URL to the new domain.
   - The Telegram webhook re-registers itself on the next start: the app calls `setWebhook` with `PUBLIC_URL`
     (`notify.py`). Check the logs for "setWebhook failed".
   - Keep the old onrender.com address working: Render keeps it.
6. **Verify:**
   - `https://dodofare.app/api/health` works.
   - `X-RateLimit-Source` is still `cf`.
   - An email confirmation link and the Telegram connect flow work end to end.

## Part B: go private when there is income worth protecting
**Trigger:** paying users, meaningful affiliate or ad income, or model work worth hiding.
1. **Create a public showcase repo** (e.g. `Faryaan-Khan/dodofare-showcase`) with:
   - README, screenshots/GIF, the live link and release notes summary;
   - `docs/engineering/` (requirements, diagrams, decision records, test plan, risks);
   - no full source code. Link to it from the owner's CV and LinkedIn.
2. **Before switching:**
   - remove `.github/workflows/refresh.yml` or slow it to hourly. Private repos get 2,000 free Actions minutes a month,
     and every-15-minutes runs use about 2,900. cron-job.org already keeps the site awake;
   - check CI and CodeQL minutes;
   - CodeQL and secret scanning need paid GitHub Advanced Security on private repos, so keep `pip-audit` + Dependabot and
     run a local secret scan (gitleaks) before pushes instead.
3. **Switch visibility:** `gh repo edit Faryaan-Khan/dodofare --visibility private --accept-visibility-change-consequences`
   (the owner confirms first). Render keeps deploying via the deploy hook, and the Render GitHub app keeps access.
4. **For job reviewers:** add them as read-only collaborators for a few weeks instead of making the repo public again.
5. **Update links** that point to the code (site footer "Source on GitHub", legal page licence link, SECURITY.md
   advisory link) to the showcase repo, or remove them.
6. **Before charging anyone:** re-read the Travelpayouts terms. Earning through affiliate links is fine; paywalling
   their price data may not be.

## Done when
- The site is reachable on the custom domain with Cloudflare protection, and emails and Telegram use the new domain.
- (Part B, when triggered) the main repo is private, the showcase repo is public and linked, workflows fit the
  private-repo minutes, and every link still works.
