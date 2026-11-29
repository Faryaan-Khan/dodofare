# Use cases and user stories

## Use-case diagram

```mermaid
flowchart LR
    T(("👤 Traveller"))
    S(("👤 Alert subscriber"))
    O(("👤 Operator"))
    FP[["Fare data provider"]]
    EM[["Email relay"]]
    TG[["Telegram"]]

    subgraph DodoFare
        UC1([Search flights: one-way / return, month / exact date])
        UC2([Compare airlines and booking sites])
        UC3([View forecast: BUY or WAIT])
        UC4([Browse deals, predicted drops, popular routes])
        UC5([Create price alert])
        UC6([Confirm email alert])
        UC7([Connect Telegram via QR / email button])
        UC8([Manage alerts via magic link])
        UC9([Receive alert])
        UC10([Stop an alert])
        UC11([Deploy and configure])
    end

    T --> UC1 & UC2 & UC3 & UC4 & UC5
    S --> UC6 & UC7 & UC8 & UC9 & UC10
    O --> UC11
    UC1 -.uses.-> FP
    UC6 -.uses.-> EM
    UC8 -.uses.-> EM
    UC9 -.uses.-> EM & TG
    UC7 -.uses.-> TG
```

## Main use cases

### UC1: Search flights
- **Actor:** Traveller · **Trace:** FR-1–FR-4, FR-8, FR-9
- **Preconditions:** none.
- **Main flow:**
  1. The traveller types an origin and destination and picks suggestions.
  2. The traveller chooses one-way or return, and whole month or exact date.
  3. The system returns fares, a summary (cheapest, typical price, BUY/WAIT) and the route on the globe.
- **Alternatives:** no cached fare for the exact date → nearest dates shown with a notice; no fares at all → booking-site links offered.
- **Postconditions:** the route is counted as a search and kept fresh for a while.

### UC5: Create price alert
- **Actor:** Traveller · **Trace:** FR-16–FR-19, FR-24
- **Main flow:**
  1. The traveller picks a date, alert types, an optional target in their currency, and email and/or Telegram.
  2. The system stores the alert and returns a private manage token to the browser.
  3. If email is new, a confirmation email is sent (with a Connect Telegram button if enabled).
  4. If Telegram was ticked, a QR code is shown.
- **Exceptions:** invalid or absurd target → rejected; too many unconfirmed alerts for one address → refused.

### UC8: Manage alerts via magic link
- **Actor:** Alert subscriber · **Trace:** FR-23, NFR-11, NFR-12
- **Main flow:**
  1. The subscriber enters their email at `/manage`.
  2. If the address has alerts, an expiring link is emailed; the page answers the same way either way.
  3. Opening the link lists all alerts for that address; the subscriber edits, pauses or deletes.
- **Exceptions:** expired link → "get a new link" page.

### UC9: Receive alert
- **Actor:** Alert subscriber (system-initiated) · **Trace:** FR-18–FR-22
- **Main flow:** a scheduled check finds a real fare that meets an alert type within the anti-spam limits and sends one message per confirmed channel with booking, manage and stop links.

## User stories

| ID | Story | Trace |
| --- | --- | --- |
| US-1 | As a traveller, I want to search any two cities so that I'm not limited to a fixed list of routes. | FR-1, FR-2 |
| US-2 | As a traveller with fixed plans, I want to search an exact date so that I see my day first. | FR-3 |
| US-3 | As a traveller, I want return-trip prices so that I can compare round trips. | FR-4 |
| US-4 | As a traveller, I want to see which airlines fly my route so that I can choose a carrier I trust. | FR-5 |
| US-5 | As a traveller, I want to click a price and land on that exact offer so that I can book it straight away. | FR-6 |
| US-6 | As a traveller in Malaysia, I want prices in ringgit so that I don't have to convert. | FR-8, FR-19 |
| US-7 | As a traveller, I want to know whether to buy now or wait so that I don't overpay. | FR-10 |
| US-8 | As a subscriber, I want an alert when the price hits my target, but not daily spam. | FR-18, FR-21 |
| US-9 | As a subscriber without Telegram on my laptop, I want to scan a QR code so that I can get alerts on my phone. | FR-24 |
| US-10 | As a subscriber on a new device, I want to manage my alerts by email so that I don't need an account. | FR-23 |
| US-11 | As the operator, I want deploys to happen only when tests pass so that broken code never goes live. | NFR-16 |
