# Design: fix the known limitations (option A)

Date: 2026-12-13 · Branch: `fix-known-limitations` (stacked on `phase-0-cleanup` / PR #1)

## Intent

When someone opens the archived repo, it should read as a finished, well-scoped project, not
a list of 16 bugs. A limitation leaves the README only when the code no longer has the
problem. The deployment stays offline. The results are proven with tests and with an
offline evaluation script whose output is committed under `reports/`.

## Goals

- Fix README limitations #1–#4, #6, #7 and #9–#16.
- Leave only scope limits:
  - forecasts past one day are recursive and only the 1-day forecast is evaluated (#5);
  - a single holdout split with no prediction intervals (#8).
- Back every number in the README with `reports/eval/latest.md`, produced by one command.

## Non-goals and anti-goals

- **Non-goals:** separate models per horizon, walk-forward backtests, intervals (option B
  and the new project), redeploying anything, Next 16.
- **Anti-goals:** dropping a limitation from the README while the bug is still there;
  tuning the model until it "wins". If naive wins, naive is served, and the report says so.

## Approaches (user picked A)

- **A. Fix the bugs and add an honest 1-day evaluation (chosen).** About 2 days.
- **B. A plus models per horizon and walk-forward backtesting.** About 1–1.5 weeks, and it
  duplicates the new project.
- **Reframing the README only:** rejected, because the bugs would stay.

## Design

### Model (`pipeline/generate_insight.py`)

One code path for every symbol. The multivariate branch is removed (see Data), and so is
the off-by-one (#3) that lived in it.

- **Features at day t use only closes ≤ t, and are all scale-free:**
  - log-return lags 1–14;
  - mean and std of returns over 7, 14 and 30 days;
  - close / SMA for 5, 10 and 20 days;
  - position within the 5-day range.
  - There is no scaler at all, since trees don't need one (#4).
- **Target:** the next-day log return, `log(close[t+1] / close[t])` (#6).
  - Converted back to price as `close[t] * exp(pred)`, so a new high is possible.
- **Split:** the last `max(30, n // 10)` targets are the holdout. A symbol needs at least
  200 rows with features and a target; with fewer it is skipped with a warning. A training row's target
  date is always before the first holdout target date.
- **Fair comparison (#2):** both models forecast one step ahead from the true `close[t]`.
  - XGBoost predicts `close[t] * exp(pred)`; naive predicts `close[t]`.
  - Metrics: MAE in price, naive MAE, MASE = MAE / naive MAE, and directional accuracy.
- **Selection (#1):** serve XGBoost only if MASE < 1.0; otherwise serve naive. There is no
  tolerance factor.
- **Final forecast (#7):**
  - The served model is refit on all rows with a known target, so forecasts start from the
    latest close.
  - Days 2–30 are recursive: each predicted close is appended and the features are
    recomputed from the extended series, so no feature is frozen.
  - Naive repeats the latest close.
- **Holt-Winters is removed** (it fixes #7 and #8 by deletion). If XGBoost raises an error,
  the job fails loudly instead of silently switching models.
- **Shared code:** a pure function `evaluate_symbol(closes) -> result` is used both by the
  pipeline and by the evaluation script, so the reported numbers come from the code that
  serves forecasts.

### Data and ingest

- **#9:**
  - Delete `ingest_metrics.py`, the three blockchain.com JSON files, the
    `bronze_daily_metrics` join and the metrics query.
  - **Flag:** this reverses your earlier "keep the JSON files". The files only fed the
    stale BTC features.
- **#10, #11:**
  - On a Bitstamp 404, fall back to Kraken.
  - Read Kraken's result key as the key in `result` other than `last`.
  - The symbol list moves to one file, `pipeline/symbols.txt`. It holds the 22 healthy
    symbols from `docs/phase-0-findings.md`, with POL in place of MATIC.
  - The `SYMBOLS` env var can still override it.
- **#12:**
  - `write_results_to_db` re-raises its errors.
  - `ingest.py` and `generate_insight.py` keep going past a failing symbol, then exit 1
    with a list of the symbols that failed.
  - A symbol with too little data is skipped with a warning; that isn't a failure.

### Database (#13, #14)

- `db/migrations/001_tables.sql`:
  - The tables are `bronze_ticks`, `model_training_runs` (now with `model_mae`,
    `naive_mae`, `mase`, `dir_acc`, `best_method`), `model_forecasts` and `insights`.
  - RLS is enabled on every table, and privileges are revoked from `anon` and
    `authenticated`.
  - `anon` and `authenticated` are created if they don't exist, for local Postgres.
- `db/migrations/002_views.sql`: the views, without the metrics join.
- `pipeline/migrate.py` applies the files in order and records them in
  `schema_migrations`; running it again does nothing.
- `run_etl.py`, `transform.sql` and `metrics.sql` are removed. Views are no longer
  recreated on every run.
- Workflows:
  - `pipeline.yml` becomes `cryptopipe-daily`, scheduled at `15 0 * * *`.
  - Steps: migrate → ingest → generate. `backfill.yml` runs the same steps.
  - Both stay disabled because there's no database; the README says so.

### API (#15)

`main.py` runs its scripts from the script's own directory, in the same order as the
workflow.

### Dashboard

- The symbol list comes from the `symbols` view, since the tables are blocked for `anon`
  now.
- The fallback list is the 22 symbols.
- The model text describes the return model; Holt-Winters is removed.
- "Evaluation" shows the stored 1-day MAE vs naive and the MASE.

### Evaluation script and report

`make eval`, which runs `python scripts/evaluate.py`:

- Fetches Bitstamp daily candles (`step=86400`) for the 22 symbols, covering the last
  1,095 days (the script's `TRAIN_WINDOW_DAYS` default).
- Saves a dated snapshot to `reports/eval/<date>/prices.csv`. It's committed so the
  results can be reproduced offline.
- Runs `evaluate_symbol` on each symbol.
- Writes `reports/eval/<date>/summary.csv` and `reports/eval/latest.md`: per symbol, the
  model MAE, naive MAE, MASE, directional accuracy, and the model served.
- The README quotes those numbers, with the date.

### Tests and CI (#16)

- **Features:** no look-ahead (changing future closes leaves features at t unchanged).
- **Alignment:** the target for row t equals `log(c[t+1]/c[t])`.
- **Split:** the training and holdout target dates don't overlap.
- **Selection rule:** only strictly MASE < 1 serves XGBoost.
- **Forecast:** 30 consecutive dates starting the day after the last close; naive repeats
  the last close.
- **Ingest:** Bitstamp and Kraken parsing from recorded fixtures (no live HTTP in tests),
  the 404 → Kraken fallback, and the exit code when a symbol fails.
- **Migrations:** apply twice to a real Postgres, and check that `anon` can't insert.
  Skipped when `DATABASE_URL` is unset.
- **API:** the existing auth tests plus a test of the step order.
- **New `.github/workflows/ci.yml`:**
  - pytest with a Postgres service;
  - `npm ci`, lint and build for the dashboard.

### README

- The archived banner stays.
- "What the code does" is updated.
- A "Results" table copied from `reports/eval/latest.md`, with its date.
- A short "Fixed after the audit" list.
- "Limitations": #5 and #8, plus "not deployed".

## Calls I made (check these)

- Remove Holt-Winters instead of fixing it.
- Delete the JSON files and `ingest_metrics.py`.
- A holdout of `max(30, n // 10)`.
- 1,095 days of evaluation history.
- Commit the price snapshot.
- Add CI. Earlier you said skip it, but #16 only goes away with it.
- Stack this branch on PR #1.

## Left to the builder

The XGBoost hyperparameters (keep them modest and fixed; no tuning against the holdout),
file layout inside `scripts/` and `tests/`, and the wording of the report.
