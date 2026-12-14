# Phase 0 design: cleanup, honesty, and bringing production back

> **Superseded (2026-12-13), not approved.** CryptoPipeline is being archived instead of
> revived. Phase 0 was reduced to honesty-only changes. The audit notes from this doc were
> moved to `docs/phase-0-findings.md`. This file is kept as a record of the option that was
> considered.

Date: 2026-12-13 · Branch: `phase-0-cleanup` · Brief: `CLAUDE.md` (Phase 0)

## Intent

CryptoPipeline is being rebuilt so that it stands up in an ML, backend or DevOps interview
and runs in production for $0. Phase 0 is the first step. Every claim the project makes
(README, dashboard copy) must be true. Anything that can change the system needs
authentication. The daily pipeline must run again against a real database. Accuracy work
(modeling, backtests) belongs to Phase 2, and Phase 0 does not touch it, apart from removing
claims about it.

## What exists today (audit, 2026-12-13)

- The production stack is gone.
  - The Supabase host returns NXDOMAIN (the project was deleted or paused).
  - The Railway backend returns 404.
  - GitHub auto-disabled the cron (`cryptopipe-hourly`) after 60 days with no commits, and
    it has no recorded runs.
  - Likely chain of events: no commits → GitHub disabled the cron → no writes → Supabase
    paused the project, then removed it.
- No table DDL exists in git, only the views (`transform.sql`, `metrics.sql`). The SQL shown
  in the README is made up.
- The tables are inferred from code: `bronze_ticks`, `bronze_daily_metrics`,
  `model_training_runs`, `model_forecasts`, `insights`.
- The `pipeline/*.json` files are not empty. They hold blockchain.com BTC exports ending in
  Aug 2025, which `ingest_metrics.py` loads on every run.
- `ForecastCard.tsx` is dead code: nothing renders it. The page instead hardcodes claims
  that aren't true ("AI-driven", "2+ years … technical indicators", "Daily at market
  close", "Advanced machine learning … technical indicators").
- The admin routes in `pipeline/main.py` have no auth, and CORS is `*`. The Next.js proxy
  `dashboard/src/app/api/refresh-data` is public.
- `main.py` hardcodes `cwd="/app"` (Railway) and skips `ingest_metrics.py` and `run_etl.py`.
- Symbol check against the live APIs on 2026-12-13:
  - MATIC has been renamed POL. Bitstamp returns 404 for `maticusd`; `polusd` is listed on
    both Bitstamp and Kraken.
  - XMR, FIL, MKR and STX return 404 on Bitstamp. The code skips a symbol on 404 and never
    falls back to Kraken, so these symbols never had data.
  - ATOM, ETC, APT and SNX are listed on Bitstamp but had 27–30 zero-volume days out of the
    last 30, with frozen closes (for example ETC fixed at 5.0000).
  - Kraken fallback bug: the response is keyed `XXBTZUSD`, but the code looks up `XBTUSD`.
    This breaks the fallback for BTC, ETH, XRP, LTC and XLM. Deferred to Phase 1.
- No secrets in git history (checked with `git log -p` and a grep for credential patterns).

## Goals

1. The README describes only what exists, and every claim can be traced to code.
2. Admin routes return 401 without `Authorization: Bearer $ADMIN_TOKEN`. CORS is limited to
   configured origins. Admin routes are rate-limited.
3. The daily pipeline runs on GitHub Actions against a new Supabase free project, with the
   schema created by versioned migrations. The dashboard on Vercel shows current data.
4. Repo hygiene: no `.DS_Store`, a `.env.example`, a `LICENSE`, and pinned Python
   dependencies.
5. The symbol list contains only assets that are live and liquid on Bitstamp.

## Non-goals (later phases)

- Restructuring into `src/cryptopipe`, pydantic-settings, logging, ruff/mypy (Phase 1).
- Any change to modeling or evaluation (Phase 2), including fixing the Kraken fallback and
  the stale BTC metrics files.
- Deploying the FastAPI service. It stays in the repo, secured, but undeployed until
  Phase 4/5.

## Anti-goals

- Inventing or keeping any number that no script in this repo produced.
- Any destructive operation on a production database.
- Leaving the anon key able to write any table.

## Approaches considered (user picked A)

- **A. Clean up and revive now (chosen).** Do all the Phase 0 items. Add plain numbered SQL
  migrations, local Postgres (compose), and a new Supabase project. Backfill, then turn the
  daily cron back on. This is the only option where "the cron runs daily" can be shown
  working. It costs about one extra day, plus a few manual steps by the owner.
- **B. Honesty only, revive in Phase 1.** Faster, but the dashboard stays broken and the
  cron change can't be checked.

## Design

### Admin routes: protect the API, remove the dashboard button (ADR 001)

- A browser can't keep a token secret, so the refresh button and the Next.js proxy route
  are removed, along with the ⌘R shortcut and the "Refresh" link in the stale-data notice.
  Manual runs go through GitHub Actions "Run workflow".
- In `pipeline/main.py`, every POST route and `/status` requires
  `Authorization: Bearer <ADMIN_TOKEN>`.
  - The comparison uses `secrets.compare_digest`.
  - If `ADMIN_TOKEN` is unset, these routes return 503 (fail closed).
- Rate limit with `slowapi` (in-memory, per IP): 5/hour on the POST routes.
- CORS: origins come from the `CORS_ORIGINS` env var (comma-separated, default empty),
  `allow_credentials=False`, methods GET/POST.
- `/health` stops returning the Python version and working directory.
- `cwd` becomes the script's own directory, and the run order matches the workflow
  (ingest → metrics → etl → insight). That way the API does the same thing the cron does.

### Database: plain numbered SQL migrations (ADR 002)

- `db/migrations/001_init.sql` creates the 5 tables, matching what the code reads and writes
  today:
  - `bronze_ticks`: unique on `(symbol, ts)`.
  - `bronze_daily_metrics`: primary key `(symbol, ds)`.
  - `model_training_runs`: primary key `run_id`, `created_at` defaults to `now()`.
  - `model_forecasts`: primary key `(run_id, ds)`, FK to runs.
  - `insights`: FK to runs, `created_at` defaults to `now()`.
- It also enables RLS on every table, with no policies, and revokes table privileges from
  `anon` and `authenticated`. The dashboard reads only views, which keep their `select`
  grants (views run with the owner's rights).
- `pipeline/migrate.py`: about 40 lines.
  - Applies `db/migrations/NNN_*.sql` in order, each in its own transaction.
  - Records applied files in `schema_migrations`.
  - Running it again is a no-op.
  - It only adds; there is no "down".
- Local development:
  - `docker-compose.yml` runs Postgres 16.
  - `db/local/00_roles.sql` creates the `anon` and `authenticated` roles, so the grants
    behave the same as on Supabase.
- Views stay in `transform.sql` and `metrics.sql`, unchanged, and are re-run by `run_etl.py`.
  Dropping and recreating a view is not destructive to data.
- The dashboard's symbol list moves from the `insights` table (now RLS-blocked) to the
  `symbols` view.

### Hosting: Supabase free plus an Actions cron (ADR 003)

- Cron: `pipeline.yml` is renamed `cryptopipe-daily`, scheduled at `15 0 * * *` (00:15 UTC,
  just after the daily candle closes), with `workflow_dispatch` kept.
- Connections use Supabase's session pooler host (IPv4), because the direct host is IPv6
  only and GitHub runners have no IPv6. The workflow sets `PGSSLMODE=require`, so libpq
  enforces TLS without code changes.
- Backfill: `backfill.yml` with `days=365` once (hourly candles, roughly 190k rows, well
  under the 500 MB free limit). Backfill runs the same 4 steps as the daily job.
- Known risk, written up in the ADR: GitHub disables scheduled workflows after 60 days with
  no commits. Mitigation until Phase 5 moves the cron onto k3s: the README notes it, and
  `gh workflow enable` re-enables it.

### Symbols (ADR 004)

- Keep 22 symbols:
  - BTC, ETH, XRP, LTC, BCH, LINK, ADA, XLM, SOL, DOT, DOGE
  - AVAX, TRX, ALGO, ICP, NEAR, HBAR, UNI, AAVE, INJ, GRT, POL
- Drop:
  - MATIC: renamed to POL.
  - XMR, FIL, MKR, STX: not listed on Bitstamp.
  - ATOM, ETC, APT, SNX: Bitstamp pair is illiquid, with frozen prices.
- Update both workflows and the dashboard's hardcoded fallback list.
- `scripts/check_symbols.py` re-runs the check from the audit, so the ADR's evidence can be
  reproduced. Its output is committed to `reports/symbols/2026-12-13.txt`.

### Hygiene (ADR 005 for pinning)

- Root `.gitignore` gains `.DS_Store`, `venv/`, `.venv/`, `__pycache__/`, `.env*` and
  `!.env.example`. Tracked `.DS_Store` files are removed from git.
- `.env.example` (root) lists the `DB_*` vars, `ADMIN_TOKEN`, `CORS_ORIGINS` and `SYMBOLS`.
  `dashboard/.env.example` lists `NEXT_PUBLIC_SUPABASE_URL` and
  `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
- Python pinning: `pipeline/requirements.in` and `requirements-dev.in`, compiled with `uv` to
  hashed `requirements.txt` and `requirements-dev.txt`, targeting Python 3.11 (what CI and
  cron use). CI keeps using plain `pip install -r`.
- `LICENSE`: MIT.
- The JSON files stay. The README says what they are and that they are stale.
- `image.png` (a screenshot of the old, overclaiming UI) is deleted, along with its README
  reference.

### Dashboard copy

- Delete `ForecastCard.tsx`.
- Replace the hardcoded "Model Information" text with facts: the model name, plus the
  feature lists that match `generate_insight.py`.
- Add a visible note that the model's evaluation is being reworked (Phase 2).
- Fix the page subtitle and the layout `<title>`.

### README

- Short and factual:
  - What it does.
  - Real architecture: Actions cron → Supabase ← Vercel dashboard. FastAPI is in the repo
    but not deployed.
  - Symbols.
  - How the pipeline works.
  - How to run it locally.
  - Known limitations, taken from the audit.
- No metrics at all, because none are measured yet.

### Tests and CI

- `tests/test_admin_auth.py`: covers no token, wrong token, right token, unset token (503),
  and the rate limit. Uses FastAPI TestClient, with subprocess runs mocked.
- `tests/test_migrations.py`:
  - Applies the migrations to Postgres twice; the second run is a no-op.
  - Checks that `anon` can't insert into `bronze_ticks`.
  - Skipped if `DATABASE_URL` is unset.
- `.github/workflows/ci.yml`: pytest with a Postgres service on PRs. Phase 1 extends it.
- Dashboard: `npm run lint` and `npm run build` must pass locally (they're added to CI in
  Phase 1).

## Owner steps (can't be done from here)

1. Create a Supabase free project, and send the session-pooler host, port, user and DB name.
   Put the password only in GitHub secrets and the local `.env`.
2. Set the GitHub Actions secrets `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_NAME`.
3. Set the Vercel env vars to the new Supabase URL and anon key, and redeploy.
4. Approve: running `migrate.py` against the new (empty) Supabase DB, triggering the
   backfill, and `gh workflow enable`.

## Done when

- Every README claim maps to code. The PR includes a claims checklist.
- Admin routes return 401 without the token (pytest).
- The daily cron runs:
  - the schedule is daily,
  - a `workflow_dispatch` run on this branch succeeds against Supabase,
  - the dashboard shows the fresh data.
- The scheduled trigger starts working once the PR is merged to `main`. CI is green.

## Left to the builder

The exact column types beyond what the code needs, the ADR wording, the README structure,
and the rate-limit storage details.
