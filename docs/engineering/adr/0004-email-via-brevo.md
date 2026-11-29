# ADR-0004: Send email through the Brevo SMTP relay

- **Status:** Accepted (v2.3)
- **Date:** 2026-11-29

## Context
Price alerts need reliable email delivery from a free/low-cost sender, with proper headers so messages reach
the inbox and can be unsubscribed in one click.

## Decision
Use the Brevo SMTP relay with a verified sender address. Messages are built with a `DodoFare` display name in
the `From` header while the bare address is passed as the SMTP envelope sender (what the relay validates).
Every message carries `List-Unsubscribe` and `List-Unsubscribe-Post` headers. Email alerts are double opt-in.

## Consequences
- ✅ Good deliverability on a free tier; standard SMTP keeps the provider swappable.
- ✅ One-click unsubscribe in Gmail/Outlook.
- ⚠️ Daily sending limits on the free tier; the per-address caps keep volume low.