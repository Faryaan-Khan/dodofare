# ADR-0001: Use the Travelpayouts / Aviasales Data API for fares

- **Status:** Accepted (v1.0; Amadeus adapter removed)
- **Date:** 2026-11-25

## Context
DodoFare needs real flight prices for any route worldwide at no or low cost. Amadeus Self-Service (the usual
free option) was shut down in July 2026. Airline and OTA sites forbid scraping; full GDS access needs paid contracts.

## Decision
Use the Travelpayouts Data API: cheapest real fares that Aviasales users found recently, across hundreds of
airlines and agencies, free with an affiliate account. Request both "all fares" and "direct only" per route
and month so more airlines appear. Use its free places and route-schedule data for autocomplete and
"airlines known to fly this route".

## Consequences
- ✅ Free, global, real prices; affiliate links can fund the service.
- ⚠️ Prices are a cache of recent searches, not a live quote: gaps on quiet routes; final price can differ.
- ⚠️ Demand data leans towards some markets, so popularity uses variety rules.
- Mitigation: label prices honestly, link to the exact source offer, refresh active routes frequently.