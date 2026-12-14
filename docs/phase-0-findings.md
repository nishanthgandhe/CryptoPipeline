# Phase 0 findings (carry into the new forecasting platform)

Audit of CryptoPipeline on 2026-12-13, before archiving it. Items marked **[checked]** were
observed directly on that date. Items marked **[platform rule]** describe how GitHub or
Supabase behave; check them against current docs before relying on them.

## 1. Why production died

- **[checked]** The Supabase project host returns NXDOMAIN. The Railway backend returns 404.
  The `cryptopipe-hourly` workflow is in state `disabled_inactivity`, and the repo has no
  recorded Actions runs.
- **[platform rule]** GitHub disables `schedule:` workflows in public repos after 60 days
  with no repository activity (commits). Scheduled runs only happen on the default branch.
- **[platform rule]** Supabase free-plan projects are paused after about a week without
  activity. Paused projects can later be removed.
- Likely chain: no commits → GitHub disables the cron → nothing writes to the DB → Supabase
  pauses the project and later removes it.
- **For the new repo:** don't rely on a GitHub `schedule:` trigger as the production
  scheduler. Run jobs in your own cluster (CronJobs), or add an alert that fires when no new
  data has arrived for more than 36 hours, so a silent stop gets noticed.

## 2. Supabase security defaults

- **[platform rule]** Supabase grants the `anon` and `authenticated` roles privileges on new
  tables in `public` by default.
- **[platform rule]** RLS is **not** enabled on tables created with SQL. The dashboard's
  Table Editor turns it on by default; `CREATE TABLE` does not.
- Combined effect: the anon key, which is public because it ships to the browser, can read
  and write those tables through the REST API unless RLS is enabled.
- **For the new repo:** every migration that creates a table should also enable RLS on it
  and revoke privileges from `anon` and `authenticated`. Expose read-only views, or better,
  serve all reads through the API. Add a test that `anon` can't insert.
- **[platform rule]** Supabase's direct DB host is IPv6-only. GitHub-hosted runners have no
  IPv6, so connect from them through the session pooler (IPv4) and set `PGSSLMODE=require`.

## 3. Data sources

- **[checked]** Kraken's `/0/public/OHLC` response is keyed by the pair's internal name, not
  the name in the request. For example, a request for `XBTUSD` returns `result["XXBTZUSD"]`.
  Other affected pairs include `XETHZUSD`, `XXRPZUSD`, `XLTCZUSD`, `XXLMZUSD`, `XETCZUSD`
  and `XXMRZUSD`. DOGE is `XDGUSD` on Kraken.
  - `ingest.py` indexes by the requested name, so its fallback raises `KeyError` for these.
  - Fix: read the single key in `result` other than `last`, or map names with
    `/0/public/AssetPairs`.
- **[checked]** `ingest.py` treats a Bitstamp 404 as "skip this symbol" and only falls back
  to Kraken on other errors.
- **[checked]** Bitstamp `/api/v2/trading-pairs-info/` and `/ohlc/` results for the
  30-symbol list:
  - 404 on Bitstamp: MATIC (renamed to POL; `polusd` is listed), XMR, FIL, MKR, STX.
    - On Kraken, XMR, FIL and STX are listed.
    - MATIC and MKR are not listed on Kraken.
  - Listed but effectively dead (zero-volume days out of the last 30; frozen closes):

    | Symbol | Zero-volume days | Distinct closes |
    |--------|------------------|-----------------|
    | ATOM | 29 | 3 |
    | ETC | 27 | 5 (latest 5.0000) |
    | APT | 30 | 2 |
    | SNX | 27 | 5 |

  - Healthy: BTC, ETH, XRP, LTC, BCH, LINK, ADA, XLM, SOL, DOT, DOGE, AVAX, TRX, ALGO, ICP,
    NEAR, HBAR, UNI, AAVE, INJ, GRT, POL.
  - **For the new repo:** validate the symbol universe with a committed script, not a
    hand-written list. Check both the listing and recent volume, and re-run it on a
    schedule.
- **[checked]** The blockchain.com JSON exports are static:
  - `trade-volume.json` covers 2024-08-21 to 2025-08-20.
  - `total-bitcoins.json` ends on 2025-08-14.
  - `market-price.json` starts in 2009 with zero prices.
  - Static snapshots used as model features go stale without any error.

## 4. Schema was never in git

- **[checked]** Only the views (`transform.sql`, `metrics.sql`) are versioned. The tables
  were created by hand.
- Inferred from the code:
  - `bronze_ticks(source, symbol, ts timestamptz, payload jsonb)`, unique `(symbol, ts)`.
  - `bronze_daily_metrics(symbol, ds date, price_usd, trade_volume_usd, total_supply)`,
    primary key `(symbol, ds)`.
  - `model_training_runs(run_id uuid, symbol, ds_next, ds_train_end, holdout_len, n_train,
    naive_mae, best_method, best_mae, vs_naive_improve, created_at)`.
  - `model_forecasts(run_id, symbol, ds, forecast_close, forecast_method)`.
  - `insights(run_id, symbol, period, headline, details, created_at)`.
- **For the new repo:** use numbered, additive migrations from day one, with a test that
  applies them twice.

## 5. Evaluation bugs (`pipeline/generate_insight.py`)

1. XGBoost is accepted when its MAE is below `naive_mae × 1.35` (multivariate) or `× 1.40`
   (price-only). In other words, it can be served while doing worse than naive.
2. Unfair baseline: XGBoost makes one-step predictions using true lags, while naive is one
   fixed price from just before the holdout, effectively an h-step forecast.
3. Off by one in the multivariate branch: targets cover rows `look_back … len-2` but are
   compared against rows `len-holdout_len … len-1`.
4. `MinMaxScaler` is fit on the full series, including the holdout.
5. The 30-day forecasts are recursive, with non-price features frozen, and are never
   evaluated.
6. The tree models predict price levels, so they can't go above the training range.
7. The Holt-Winters branch fits on the training split only, so its forecasts start at least
   14 days in the past. Its naive fallback repeats the last training close.
8. The Holt-Winters "< 44 rows" path is unreachable because of the earlier "< 60 rows" skip.
9. Single holdout split: no walk-forward evaluation and no intervals.
10. Errors are swallowed (`write_results_to_db`, `ingest_metrics.py`).

## 6. Product and UX lessons

- A public dashboard can't keep a secret, so any "run the pipeline" button in a public UI
  is either unauthenticated or pointless. Admin actions belong in CI ("Run workflow") or
  behind a real login.
- **[checked]** Dashboard copy had drifted from the code ("AI-driven", "2+ years … technical
  indicators", "Daily at market close" for an hourly job). A component that parsed metrics
  with regexes (`ForecastCard.tsx`) was never rendered. Generate UI text from data the
  pipeline writes, not from hardcoded strings.

## 7. Status after the fixes (branch `fix-known-limitations`, 2026-12-14)

| Finding | Status |
|---|---|
| §1 Actions cron and Supabase pause | Not fixed here. The deployment stays offline. The cron is now daily, but GitHub still disables it after 60 days with no commits. |
| §2 Supabase defaults (RLS, anon grants) | Fixed. `001_tables.sql` enables RLS and revokes anon on every table; tested. |
| §3 Kraken key naming, 404 skip | Fixed and tested with recorded responses. DOGE maps to `XDGUSD`. |
| §3 Dead or illiquid symbols | Fixed. `pipeline/symbols.txt` lists the 22 healthy symbols. |
| §3 Stale blockchain.com files | Removed, along with `ingest_metrics.py`. |
| §4 Schema not in git | Fixed. `db/migrations/` plus `pipeline/migrate.py`. |
| §5 items 1–4, 6–8, 10 | Fixed (`pipeline/model.py`, `generate_insight.py`). Holt-Winters removed. |
| §5 item 5 (30-day forecasts not evaluated) | Still open. Days 2–30 are recursive and not evaluated. |
| §5 item 9 (single split, no intervals) | Still open. |
| §6 Dashboard claims and refresh button | Fixed. The dashboard shows the stored evaluation text. |

Result after the fixes: XGBoost beat naive on 0 of 22 symbols at 1 day (median MASE 1.052,
`reports/eval/latest.md`).
