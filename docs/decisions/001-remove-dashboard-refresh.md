# 001: Remove the dashboard refresh button; token-protect the admin API

Date: 2026-12-13 · Status: accepted

## Context

The dashboard's "Refresh Data" button called a public Next.js route (`/api/refresh-data`),
which called `POST /refresh-data-sync` on the FastAPI backend. Neither had authentication,
and CORS was `*`, so anyone could start a full pipeline run of around 15 minutes. The
project is being archived and the deployment is offline, but the code should still not
show an unauthenticated trigger as normal.

## Options considered

1. **Keep the button and add a token to the proxy.** The browser can't keep a secret. The
   token would either be shipped to every visitor or stored server-side behind a proxy that
   anyone can call. Neither is real auth.
2. **Keep the button behind a user login.** Too much work for an archived project.
3. **Remove the button and proxy; require a bearer token on the API's admin routes (chosen).**

## Decision

- Delete the refresh button, the ⌘R shortcut, the refresh link in the stale-data notice, and
  `dashboard/src/app/api/refresh-data/route.ts`.
- The POST routes in `pipeline/main.py` require `Authorization: Bearer $ADMIN_TOKEN`:
  - The comparison is constant-time (`secrets.compare_digest`).
  - It fails closed: if `ADMIN_TOKEN` is unset or empty, they return 503.
  - A missing or wrong token gets 401.
- Read-only routes (`/`, `/health`, `/status`) stay public.
- Manual runs go through GitHub Actions "Run workflow".
- As agreed for this archived repo, no rate limiting or CORS changes.

## Tradeoffs

- No one-click refresh from the UI. That's acceptable, since there is no live deployment.
- A single shared token has no per-user audit trail. Good enough for one owner.
- `/status` can show the last error string. That's acceptable for an offline service, but a live
  deployment should not expose it.
