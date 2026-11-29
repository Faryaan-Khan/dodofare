# ADR-0003: Deploy through a deploy hook after CI passes

- **Status:** Accepted (v2.0)
- **Date:** 2026-11-27

## Context
The Render service was first created from a public repository URL, so Render couldn't auto-deploy on push.
More importantly, auto-deploy on push would ship code even when tests fail.

## Decision
A GitHub Actions workflow triggers Render's deploy hook (stored as an encrypted repository secret) only after
the CI workflow succeeds on `main`.

## Consequences
- ✅ Broken code never reaches production; one consistent pipeline.
- ✅ Works regardless of how the hosting service is linked to the repository.
- ⚠️ The deploy hook is a secret: rotate it in Render and GitHub if it ever leaks.