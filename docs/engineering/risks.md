# Risks and limitations

## Risk register
| ID | Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- | --- |
| R-1 | Fare provider changes or withdraws its free API | Medium | High | Adapter isolated in one module; site keeps working on stored data; alternative providers listed in ADR-0001 |
| R-2 | Cached prices differ from the live booking price | High | Medium | Clear labelling; every price links to the exact source offer; frequent refresh of active routes |
| R-3 | Forecasts are wrong for a given trip | Medium | Medium | Error published honestly (on real fares and as a backtest vs a naive baseline); "estimate, not a guarantee" copy |
| R-4 | Alert spam or abuse of the email form | Medium | High | Double opt-in, per-address caps, rate limits, no enumeration, one-click unsubscribe |
| R-5 | Leaked secrets (API tokens, deploy hook, SMTP) | Low | High | Secrets only in Render/GitHub encrypted settings; hashed tokens; rotation documented |
| R-6 | Vulnerable dependency | Medium | Medium | Dependabot, `pip-audit` in CI, CodeQL |
| R-7 | Free-tier limits (sleep, memory, email quota) | Medium | Medium | Keep-awake pings, lazy loading, bounded caches; upgrade path in ADR-0002 |
| R-8 | Schedule data lists outdated routes | Medium | Low | Labelled as schedule data; filtered to known active airlines; "check with the airline" |
| R-9 | Demand data skewed to some markets | High | Low | Variety rules for popular routes, deals and drops |
| R-10 | A third party changes its deep-link format | Medium | Low | Links verified per release; Aviasales exact-offer link is always first |

## Limitations (current release)
- One adult, economy only; no multi-city itineraries.
- Forecasts cover one-way fares; return trips show real prices without a forecast.
- Prices are recent cached fares, not seat-level live quotes.
- Coverage depends on what travellers searched recently; quiet routes and dates can have gaps.
- No hotels (trivago-style hotel search is out of scope).

## Review 2026-12-01
| Risk | Status |
| --- | --- |
| Rate limits bypassed with a fake `X-Forwarded-For` header | Found and fixed in v2.5.1 (limits keyed on the client IP set by Cloudflare) |
| Secrets committed to git | Checked: none in the full history; secret scanning and push protection on |
| Database outgrows the free 0.5 GB | Mitigated: daily clean-up and size logging (v2.5.1) |
| Forecast error flattered by testing on training data | Fixed: the published error is now measured on later data the model never saw |
| Application-level flood from many IPs | Accepted on the free plan; upgrade path is a custom domain on your own Cloudflare account plus a paid Render plan |