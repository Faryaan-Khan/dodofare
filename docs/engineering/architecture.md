# Architecture

## 1. System context (C4 level 1)

```mermaid
flowchart TB
    traveller(["👤 Traveller<br/>web browser / phone"])
    dodo["<b>DodoFare</b><br/>flight prices, forecasts, alerts"]
    fares[["Travelpayouts / Aviasales<br/>fare cache, places, route data"]]
    fx[["Exchange-rate API"]]
    mail[["Brevo SMTP relay"]]
    tg[["Telegram Bot API"]]
    booking[["Booking sites & airlines"]]
    cron[["cron-job.org / GitHub Actions<br/>keep-awake pings"]]

    traveller -- "searches, alerts (HTTPS)" --> dodo
    dodo -- "fares, places, routes" --> fares
    dodo -- "daily rates" --> fx
    dodo -- "alert & confirmation emails" --> mail
    dodo <-- "webhook / messages" --> tg
    traveller -- "books via deep links" --> booking
    cron -- "wake-up ping" --> dodo
```

## 2. Containers (C4 level 2)

```mermaid
flowchart LR
    subgraph Browser
        ui["Static front end<br/>vanilla JS · Chart.js · globe.gl"]
    end
    subgraph Render["Render web service (stateless, N instances)"]
        api["FastAPI app<br/>REST API · security middleware · cache"]
        jobs["Background jobs (in-process)<br/>fast refresh · full refresh · retrain · alerts<br/>serialised by a DB lock"]
    end
    db[("Neon PostgreSQL<br/>fares · offers · routes · watches · alerts<br/>tokens · trained model")]
    gh["GitHub Actions<br/>CI · CodeQL · audit · deploy hook"]

    ui -- JSON/HTTPS --> api
    api <--> db
    jobs <--> db
    gh -- "deploy after tests pass" --> Render
```

**Key properties**
- **Stateless web tier:** any instance can serve any request; state lives in Postgres (including the trained model), so the service scales horizontally.
- **Single-runner jobs:** every instance runs a lightweight scheduler, but a row in a lock table guarantees each refresh runs on exactly one instance.
- **Two refresh speeds:** busy/watched routes about every 2 minutes; all tracked routes and model retraining every 15 minutes.
- **Graceful degradation:** each integration can fail without taking the site down.

## 3. Sequence: search (one-way)

```mermaid
sequenceDiagram
    autonumber
    actor T as Traveller
    participant UI as Front end
    participant API as DodoFare API
    participant DB as PostgreSQL
    participant FP as Fare provider

    T->>UI: choose route + month / exact date
    UI->>API: GET /api/search
    API->>API: validate input, rate-limit visitor
    API->>DB: was this route+month fetched in the last few minutes?
    alt stale or missing
        API->>FP: cheapest fares (all + direct)
        FP-->>API: offers
        API->>DB: replace today's snapshot + per-airline offers
    end
    API->>DB: read fares, offers, route metadata
    API->>API: model: expected price, drop outlook, BUY/WAIT
    API-->>UI: fares, airlines, summary
    UI-->>T: table, globe arc, booking links
```

## 4. Sequence: alert lifecycle

```mermaid
sequenceDiagram
    autonumber
    actor S as Subscriber
    participant UI as Front end
    participant API as DodoFare API
    participant DB as PostgreSQL
    participant M as Email relay
    participant TG as Telegram
    participant J as Refresh job

    S->>UI: create alert (types, target in own currency, email / Telegram)
    UI->>API: POST /api/watches
    API->>DB: store alert (token stored hashed)
    API-->>UI: private manage token (+ Telegram QR link)
    API->>M: confirmation email (signed confirm link, Connect Telegram button)
    S->>API: click confirm link
    API->>DB: mark address confirmed
    opt Telegram
        S->>TG: scan QR, press Start
        TG->>API: webhook /start (secret header checked)
        API->>DB: link chat to alert
    end
    loop every few minutes
        J->>DB: latest real fare for each active alert
        J->>J: evaluate alert types + anti-spam limits
        alt due
            J->>M: alert email (book · manage · stop links)
            J->>TG: alert message
            J->>DB: record alert, update limits
        end
    end
```

## 5. Sequence: "Manage my alerts" magic link

```mermaid
sequenceDiagram
    autonumber
    actor S as Subscriber
    participant P as /manage page
    participant API as DodoFare API
    participant DB as PostgreSQL
    participant M as Email relay

    S->>P: enter email
    P->>API: POST /api/manage/request
    API->>API: rate-limit
    alt address has alerts
        API->>DB: store hash of a new random token (expires)
        API->>M: email link /manage#t=token
    end
    API-->>P: same answer either way (no enumeration)
    S->>P: open link (token stays in #fragment)
    P->>API: GET /api/manage (X-Manage-Token header)
    API->>DB: look up token hash, check expiry
    API-->>P: that address's alerts only
    S->>P: edit / pause / delete
    P->>API: PATCH / DELETE /api/manage/watches/{id}
    API->>DB: verify the alert belongs to that address, apply change
```

## 6. Data model (ER diagram)

```mermaid
erDiagram
    ROUTES ||--o{ FARES : "priced as"
    ROUTES ||--o{ FARE_OFFERS : "offered by airlines"
    ROUTES ||--o{ SEARCH_EVENTS : "searched"
    ROUTES ||--o| POPULAR : "ranked weekly"
    ROUTES ||--o{ WATCHES : "watched"
    WATCHES ||--o{ ALERTS : "sends"
    MANAGE_TOKENS }o--o{ WATCHES : "grants access by email"

    ROUTES {
        string code PK "e.g. KUL-LHR"
        string origin_name
        string dest_name
        float origin_lat
        float dest_lat
        int searches
        bool featured
    }
    FARES {
        int id PK
        string route FK
        date observed "snapshot day"
        date depart
        float price "USD"
        string source "live or baseline"
        string carrier
        datetime fetched_at
    }
    FARE_OFFERS {
        int id PK
        string route FK
        date depart
        string carrier
        float price
        int transfers
    }
    WATCHES {
        int id PK
        string token "SHA-256 hash"
        string route FK
        date depart
        string currency
        float target_local
        string modes
        bool paused
        string email
        bool email_verified
        string telegram_chat_id
        int alert_count
    }
    ALERTS {
        int id PK
        int watch_id FK
        string kind
        string message
        datetime created
    }
    MANAGE_TOKENS {
        string token_hash PK
        string email
        datetime expires
    }
    SEARCH_EVENTS {
        int id PK
        string route
        datetime at
    }
    POPULAR {
        string code PK
        int rank
        float score
    }
```

Also stored: `model_store` (versioned trained models), `job_lock` (single-runner background jobs).

## 7. State diagram: an alert

```mermaid
stateDiagram-v2
    [*] --> Pending: created with email
    [*] --> Active: created with Telegram only
    Pending --> Active: confirm link clicked / magic link opened
    Pending --> [*]: never confirmed, trip departs
    Active --> Notified: real fare meets an alert type within limits
    Notified --> Active: cooldown passes
    Active --> Paused: paused via Manage
    Paused --> Active: resumed
    Active --> Exhausted: lifetime alert cap reached
    Active --> [*]: stopped (link, /stop, delete) or trip departs
    Paused --> [*]: deleted or trip departs
    Exhausted --> [*]: trip departs
```

## 8. Deployment
- **CI (GitHub Actions):** tests + dependency audit on every push; CodeQL weekly and on push.
- **CD:** a separate workflow calls the hosting provider's deploy hook only after CI succeeds on `main`.
- **Schema changes:** additive migrations run automatically at start-up (new tables/columns), so deploys need no manual steps.
