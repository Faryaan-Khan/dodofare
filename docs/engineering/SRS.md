# Software Requirements Specification: DodoFare

| | |
| --- | --- |
| **Product** | DodoFare (formerly Skyward): live flight prices, fare forecasts and price alerts |
| **Version of this document** | 1.0, for release v2.4 |
| **Owner** | Faryaan Khan |
| **Status** | Baselined; requirements marked *Could*/*Won't* are candidates for later releases |

## 1. Introduction

### 1.1 Purpose
This document specifies what DodoFare must do (functional requirements, **FR**) and how well it must do it
(non-functional requirements, **NFR**). It is the reference for design, testing and change control. Every
requirement has an ID, a MoSCoW priority and testable acceptance criteria. The [test plan](test-plan.md)
traces each FR to automated tests.

### 1.2 Scope
DodoFare is a public web application that:
- searches real flight fares between any two cities or airports worldwide, one-way or return, for a month or an exact date;
- compares airlines and links travellers to booking sites (DodoFare never sells tickets or takes payment);
- forecasts how a fare is likely to move and advises *buy* or *wait*;
- sends opt-in price alerts by email and Telegram, managed without an account.

**Out of scope:** ticket sales and payments, user accounts, seat maps, ancillaries, multi-city itineraries,
cabin classes other than economy, and more than one passenger (see §6).

### 1.3 Definitions
| Term | Meaning |
| --- | --- |
| Fare | The cheapest real price found for a route and departure date, from the fare data provider's cache of recent searches |
| Route | An ordered origin–destination pair of IATA city or airport codes, e.g. `KUL-LHR` |
| Watch / alert | A traveller's request to be notified about a route and date |
| Magic link | A private, expiring link emailed to a traveller to manage their alerts without signing in |
| Typical price | The route's usual price level, derived from its real fares |

### 1.4 Stakeholders
| Stakeholder | Interest |
| --- | --- |
| Traveller (primary user) | Find cheap fares quickly, know when to book, get timely alerts without spam |
| Owner / operator | A reliable, low-cost, secure service; a portfolio-quality codebase |
| Fare data provider (Travelpayouts / Aviasales) | Fair use of the API; correct attribution and affiliate links |
| Booking sites and airlines | Referral traffic with accurate deep links |
| Email relay (Brevo) and Telegram | Compliant, non-abusive messaging |
| Recruiters / reviewers | Evidence of sound engineering practice |

## 2. Overall description

### 2.1 Product perspective
A single stateless web service (API + static front end) backed by PostgreSQL, deployed on a PaaS, with
external integrations for fares, places, exchange rates, email and Telegram. See [architecture](architecture.md).

### 2.2 User classes
- **Anonymous traveller**: searches, compares, reads forecasts. No sign-up.
- **Alert subscriber**: has at least one confirmed alert, identified only by email address and/or Telegram chat.
- **Operator**: deploys and configures the service; has an admin token for maintenance endpoints.

### 2.3 Constraints
- Free/low-cost hosting tier (sleeps when idle; limited memory).
- Fare data is a cache of recent searches, not a live airline quote.
- Must run with no fare token at all (demo mode).

### 2.4 Assumptions and dependencies
Travelpayouts Data API, Travelpayouts places autocomplete and route data, open.er-api.com exchange rates,
Brevo SMTP relay, Telegram Bot API, jsDelivr CDN (charts and 3D globe), Render and Neon.

## 3. Functional requirements

Priority uses **MoSCoW**: **M**ust, **S**hould, **C**ould, **W**on't (this release).

### 3.1 Search and fares
| ID | Requirement | Priority | Acceptance criteria |
| --- | --- | --- | --- |
| FR-1 | The system shall let a traveller choose origin and destination from any city or airport worldwide via autocomplete. | M | Typing ≥ 2 characters returns matching cities/airports with IATA codes; selecting fills the field. |
| FR-2 | The system shall show the cheapest real one-way fare for every available date in a chosen month. | M | A search returns a list of dates with price, airline, stops and a booking link. |
| FR-3 | The system shall support searching an exact departure date. | S | With an exact date, the response identifies that date and shows that month's fares around it. |
| FR-4 | The system shall support return trips (whole months or exact dates). | S | A return search lists real round-trip fares, cheapest first, with outbound and return dates. |
| FR-32 | Return searches over whole months shall respect a length of stay chosen by the traveller (default: at least 2 nights) and show the best trip for each typical stay (weekend, a week, two weeks, longer). | S | No result is shorter than the chosen minimum stay; one best trip per stay band is listed. |
| FR-33 | Return searches with exact dates shall always show the fares for exactly those dates, even when they are not cheap. | M | Every listed trip departs and returns on the chosen dates. |
| FR-34 | The system shall offer "mix and match" return options: two one-way tickets, possibly on different airlines, with a booking link for each leg and the saving versus the cheapest return ticket. | S | Each pair respects the stay length, shows both legs' links, and is ordered by total price. |
| FR-5 | The system shall compare airlines on a route: each airline's cheapest current fare, and airlines known to fly the route (direct or one stop). | S | The comparison lists airlines cheapest-first; "known to fly" lists direct and one-stop carriers with hubs. |
| FR-6 | Every real price shown shall link to that exact offer at its source; predictions shall not. | M | Price elements are links to the source offer; forecast figures are not links to purchases. |
| FR-7 | The system shall offer "compare on" links to other major booking sites and the airline's own site for the chosen dates. | S | Each fare has links that open the same search on the named sites. |
| FR-8 | The system shall display prices in any of 160+ currencies chosen by the traveller. | M | Switching currency re-renders all prices; the choice persists in the browser. |
| FR-9 | Prices for active routes shall refresh automatically. | M | Busy and watched routes update about every 2 minutes; all tracked routes at least every 15 minutes. |

### 3.2 Forecasting and discovery
| ID | Requirement | Priority | Acceptance criteria |
| --- | --- | --- | --- |
| FR-10 | The system shall forecast a one-way fare's expected price for every remaining purchase day and advise BUY or WAIT. | M | A forecast returns a curve, the expected low, its date and a BUY/WAIT call. |
| FR-11 | The system shall forecast routes it has only just started tracking. | S | A brand-new route returns a forecast once one batch of real fares exists. |
| FR-12 | The system shall list "predicted price drops" across tracked routes, each with a confidence label; when no drop is significant it shall show the trips closest to a drop and best-time-to-buy picks rather than an empty list. | S | A list of fares expected to fall, with predicted price, best day to buy and confidence; the list is never empty while live prices exist. |
| FR-30 | The system shall give a model call for return trips: one per leg (as one-way fares) and for the total. | S | A return search returns BUY/WAIT for each leg and the combined current and expected-low totals. |
| FR-13 | The system shall list "deals": real fares well below the route's expected price, with variety. | S | Deals are sorted by saving and no single destination dominates. |
| FR-14 | The system shall show "popular this week" routes, recomputed weekly from traveller searches and worldwide demand. | C | The list updates weekly; automatic page refreshes don't count as searches. |
| FR-15 | The system shall publish its forecast error, measured on real fares. | S | The dashboard and guide page show the error as a percentage, from data the model was not trained on. |

### 3.3 Price alerts
| ID | Requirement | Priority | Acceptance criteria |
| --- | --- | --- | --- |
| FR-16 | A traveller shall create an alert for a route and date by email and/or Telegram, without an account. | M | Creating an alert returns a private manage token kept in the browser. |
| FR-17 | Email alerts shall require double opt-in. | M | No alert email is sent until the confirmation link is clicked. |
| FR-18 | The traveller shall choose one or more alert types: target price, best time to buy, lowest so far, weekly summary. | S | Each type triggers only under its own conditions (see test plan). |
| FR-19 | Targets shall be stored and shown in the traveller's currency. | M | A target of RM1,000 is stored, compared and displayed as RM1,000 in all channels. |
| FR-20 | Alerts shall fire only on a real, currently buyable price, never on a forecast. | M | No alert is sent for a trip with no current real fare. |
| FR-21 | Alerts shall not spam: per-trip and per-address daily caps, a minimum further price drop before repeating, and a lifetime cap per alert. | M | Repeated checks within the limits send nothing extra (see test plan). |
| FR-22 | Every alert message shall include a one-click stop link; emails shall also include a "manage my alerts" link. | M | Following the stop link deletes the alert; emails carry List-Unsubscribe. |
| FR-23 | A traveller shall manage all alerts for their email on any device via an emailed magic link (edit target/currency/types, pause, delete). | S | The link lists only that email's alerts, expires, and refuses other people's alerts. |
| FR-24 | Telegram linking shall work from a phone: a QR code on the site and a "Connect Telegram" button in the confirmation email. | S | Scanning the QR or tapping the button and pressing Start links the chat. |
| FR-35 | A linked Telegram chat shall be paired with the alert's email once that email is confirmed (held until then); all current and future alerts for that email then also go to Telegram without re-linking. The traveller can see and remove the pairing on the Manage page. | S | After confirmation, a new alert for the same email reports Telegram as connected; unlinking stops Telegram for all that email's alerts. |
| FR-36 | Creating an alert for an already-confirmed email shall send a short "alert set" receipt instead of another confirmation; the Telegram connect message shall list the chosen alert types and the real limits. | S | The receipt arrives; the Telegram reply names every chosen type and the once-a-day / once-a-week limits. |

### 3.4 Information and transparency
| ID | Requirement | Priority | Acceptance criteria |
| --- | --- | --- | --- |
| FR-25 | The system shall provide a plain-language "How it works" guide with a section for curious users. | S | `/how` explains sourcing, forecasting, alerts, privacy and limits. |
| FR-26 | The system shall state data sources, licences, affiliate relationships, terms and privacy. | M | Footer and legal page show attributions and terms. |

### 3.5 Won't (this release)
| ID | Requirement | Priority |
| --- | --- | --- |
| FR-27 | Multi-city itineraries | W |
| FR-28 | Business / first class fares | W |
| FR-29 | Multiple passengers and child fares | W |
| FR-31 | Hotel search (e.g. trivago-style) | W |

## 4. Non-functional requirements

| ID | Category | Requirement | Priority | Acceptance criteria |
| --- | --- | --- | --- | --- |
| NFR-1 | Performance | Cached API responses shall return quickly; searches with a fresh fetch shall complete within a few seconds. | M | Cached endpoints < 300 ms server time; uncached search < 5 s at p95. |
| NFR-2 | Performance | The page shall stay responsive; the 3D globe shall load only when visible. | S | The globe library isn't downloaded until the globe scrolls into view. |
| NFR-3 | Scalability | The web tier shall be stateless so it can scale horizontally. | M | All state is in the database; background jobs are serialised by a database lock. |
| NFR-4 | Scalability | External API usage shall be bounded. | M | Per-visitor search rate limits; repeat searches within minutes are served from the database. |
| NFR-5 | Availability | The service shall keep serving if a dependency fails (fare API, rates, email, Telegram). | M | Failures are logged and degrade gracefully (stale data, channel skipped). |
| NFR-6 | Availability | The site shall remain warm on the free tier. | S | An external scheduler pings the site every 10 minutes. |
| NFR-7 | Security | The browser surface shall be hardened. | M | Strict CSP (no inline scripts), HSTS, frame denial, no-sniff, referrer policy, SRI on CDN scripts. |
| NFR-8 | Security | Inputs shall be validated server-side and output escaped client-side. | M | Invalid routes, dates, currencies, targets and oversize bodies are rejected; all text is escaped. |
| NFR-9 | Security | Secrets shall never be stored in the repository; tokens shall be stored hashed; links shall be signed. | M | Manage tokens and magic-link tokens stored as hashes; confirm/unsubscribe/Telegram links are HMAC-signed. |
| NFR-10 | Security | Dependencies shall be monitored for vulnerabilities. | M | CI runs a dependency audit and CodeQL; Dependabot proposes updates. |
| NFR-11 | Privacy | The system shall collect the minimum personal data and never expose email addresses through the API. | M | No accounts or tracking; email addresses are never returned; magic-link token stays in the URL fragment. |
| NFR-12 | Privacy | Alert management shall not reveal whether an address has alerts. | M | The magic-link request returns the same response for any address. |
| NFR-13 | Usability | The interface shall work on phones and desktops, in dark and light modes. | M | Responsive layout; theme toggle persists; no horizontal scroll at 375 px. |
| NFR-14 | Usability | Number inputs shall accept digits only and offer themed steppers. | S | "-", "+", "e" and pasted non-digits are blocked; minimum value 1. |
| NFR-15 | Accessibility | Controls shall be keyboard-usable and labelled. | S | Form fields have labels; toggles expose pressed state; autocomplete supports arrow keys. |
| NFR-16 | Maintainability | Changes shall be deployed only after automated tests pass. | M | The deploy workflow runs only after a successful CI run on `main`. |
| NFR-17 | Maintainability | Releases shall follow semantic versioning with a changelog. | M | Each release is tagged and listed in CHANGELOG.md; old releases are left untouched. |
| NFR-18 | Accuracy | The forecast error shall be measured honestly on real fares and published. | S | Error reported on held-out real fares and as a backtest against a naive baseline. |
| NFR-19 | Compliance | Third-party terms, licences and attributions shall be respected. | M | Attributions on site and in NOTICE.md; no scraping of booking sites. |

## 5. External interfaces
- **User interface:** responsive web dashboard (`/`), guide (`/how`), alert management (`/manage`), legal page.
- **REST API:** JSON endpoints under `/api/*` (interactive docs available locally only).
- **Integrations:** fare data API, places autocomplete, route schedule data, exchange rates, SMTP relay, Telegram Bot API (webhook).

## 6. Limitations
See [risks and limitations](risks.md).
