# ADR-0002: Host on Render with a Neon PostgreSQL database

- **Status:** Accepted
- **Date:** 2026-11-25

## Context
The service must be public, cheap to run, and able to scale without code changes. Free hosting tiers sleep
when idle and have ephemeral disks.

## Decision
Run a stateless FastAPI web service on Render and keep all state (fares, alerts, tokens and the trained
model) in Neon serverless PostgreSQL. Background jobs run in-process, serialised across instances by a
database lock. An external scheduler pings the site every 10 minutes.

## Consequences
- ✅ Horizontal scaling by adding instances; no shared disk needed; one deployable unit.
- ✅ Additive schema migrations at start-up keep deploys hands-off.
- ⚠️ Free tier sleeps and has limited memory: keep-awake pings; memory-conscious caching.
- ⚠️ Rate limits are per instance; at larger scale move them (and caches) to Redis.