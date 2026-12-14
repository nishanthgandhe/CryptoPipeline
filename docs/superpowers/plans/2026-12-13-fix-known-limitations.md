# Fix Known Limitations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix README limitations #1–4, 6, 7, 9–16 in code, and prove the model with an
offline evaluation whose output is committed under `reports/eval/`.

**Architecture:** The pure modeling logic moves to `pipeline/model.py`, which has no I/O.
It's shared by `pipeline/generate_insight.py` (DB in/out) and `scripts/evaluate.py`
(Bitstamp → CSV → report). The schema lives in numbered SQL migrations applied by
`pipeline/migrate.py`. CI runs pytest against a Postgres service, plus the dashboard's lint
and build.

**Tech Stack:** Python 3.11 (CI), pandas, numpy, xgboost, psycopg 3, requests, FastAPI,
pytest; Next.js 15.5.29; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-13-fix-known-limitations-design.md`

## Global Constraints

- Target: next-day log return `log(close[t+1] / close[t])`. Features use only closes ≤ t.
  No scaler.
- Holdout = last `max(30, n // 10)` rows. A symbol is skipped (with a warning, not a
  failure) if it has fewer than **200** usable rows.
- Selection: `"xgboost"` only if MASE < 1.0 (strictly); otherwise `"naive"`. No tolerance
  factor.
- MASE here means model MAE / naive MAE on the same holdout days. Both forecasts are one
  step ahead from the true `close[t]`.
- XGBoost hyperparameters are fixed and modest. No tuning against the holdout.
- No live HTTP in tests. Postgres tests are skipped when `DATABASE_URL` is unset.
- The 22 symbols: BTC, ETH, XRP, LTC, BCH, LINK, ADA, XLM, SOL, DOT, DOGE, AVAX, TRX, ALGO,
  ICP, NEAR, HBAR, UNI, AAVE, INJ, GRT, POL (all `-USD`).
- Every README number comes from `reports/eval/latest.md`, with its date.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Before each commit, check `git diff --cached` for secrets.

## Review Focus

1. **Gaps in daily data:** `price_daily` can skip days. Features are positional (row-based),
   and forecast dates are `last_date + k days`. Test: forecasting from a series with a
   missing day still returns 30 consecutive calendar dates (Task 1).
2. **A non-positive or NaN close:** the log return would be NaN or -inf. Expected: drop
   non-positive and NaN closes before building features. Test:
   `test_bad_closes_are_dropped` (Task 1).
3. **A symbol right at 200 rows:** expected to evaluate, not skip. Test at exactly the
   threshold (Task 1).
4. **Kraken sends `error: [...]` with an empty result:** expected a clear exception, not a
   KeyError. Test: `test_kraken_error_payload_raises` (Task 3).
5. **A migration file fails halfway:** its transaction rolls back, and it isn't recorded as
   applied. Test: `test_failed_migration_not_recorded` (Task 4).

---

### Task 1: Pure model module

**Files:**
- Create: `pipeline/model.py`
- Test: `tests/test_model.py`

**Interfaces:**
- Produces:
  - `MIN_ROWS = 200`, `HORIZON_DAYS = 30`, `FEATURE_COLUMNS: list[str]`.
  - `clean_closes(close: pd.Series) -> pd.Series`: float, sorted `DatetimeIndex`, with NaN
    and values ≤ 0 dropped.
  - `build_features(close: pd.Series) -> pd.DataFrame`, indexed like `close`, with columns
    `FEATURE_COLUMNS`:
    - `ret_lag_1..14`;
    - `ret_mean_7/14/30`, `ret_std_7/14/30`;
    - `close_sma_5/10/20` (close / SMA);
    - `range_pos_5`.
  - `build_target(close: pd.Series) -> pd.Series`: next-day log return, NaN on the last row.
  - `make_dataset(close) -> tuple[pd.DataFrame, pd.Series]`: rows where all features and
    the target are non-NaN.
  - `holdout_len(n: int) -> int` = `max(30, n // 10)`.
  - `choose_method(mase: float) -> str`.
  - `make_model() -> xgb.XGBRegressor`, with fixed parameters `n_estimators=200`,
    `max_depth=3`, `learning_rate=0.05`, `subsample=0.8`, `colsample_bytree=0.8`,
    `random_state=42`, `n_jobs=1`.
  - `@dataclass EvalResult`: `model_mae`, `naive_mae`, `mase`, `dir_acc` (float);
    `best_method` (str); `n_train`, `holdout_len` (int); `train_end`, `last_date` (date).
  - `class InsufficientData(Exception)`.
  - `evaluate_symbol(close: pd.Series) -> EvalResult`. Raises `InsufficientData` below
    `MIN_ROWS`.
  - `fit_final(close: pd.Series) -> xgb.XGBRegressor`: trained on every row of
    `make_dataset`.
  - `forecast(close: pd.Series, method: str, model=None, horizon: int = HORIZON_DAYS) -> dict[date, float]`.

- [ ] **Step 1: Write the failing tests** in `tests/test_model.py`, using synthetic series
  (`np.random.default_rng(0)` geometric random walk, 400 days):
  - `test_features_have_no_lookahead`: perturb `close[t+1:]` ×2. Then
    `build_features(...).loc[:t]` is unchanged (`pd.testing.assert_frame_equal`).
  - `test_target_alignment`: `build_target(c).iloc[i] == np.log(c.iloc[i+1]/c.iloc[i])`,
    and the last value is NaN.
  - `test_holdout_len`: `holdout_len(200) == 30`, `holdout_len(1000) == 100`.
  - `test_train_and_holdout_targets_do_not_overlap`: with `X, y = make_dataset(c)` and
    `h = holdout_len(len(y))`, the train target dates (`y.index[:-h] + 1 day`) all fall
    before `y.index[-h]`. `evaluate_symbol(c).train_end < y.index[-h].date()`.
  - `test_choose_method`: `0.999 → "xgboost"`, `1.0 → "naive"`, `1.2 → "naive"`.
  - `test_naive_mae_is_one_step_random_walk`: `evaluate_symbol(c).naive_mae` equals
    `mean(|c[t+1]-c[t]|)` over the holdout targets.
  - `test_insufficient_data_raises`: a series yielding 199 dataset rows raises.
  - `test_exactly_min_rows_evaluates`: a series yielding exactly 200 dataset rows returns
    an `EvalResult`.
  - `test_bad_closes_are_dropped`: NaN, 0 and -1 values are removed by `clean_closes`, and
    `build_features` has no inf.
  - `test_forecast_naive_repeats_last_close`: 30 values, all `== c.iloc[-1]`.
  - `test_forecast_dates_consecutive_even_with_gap`: drop one day from the middle of `c`.
    Forecast keys are `last_date + 1 … + 30` days.
  - `test_forecast_xgboost_can_exceed_training_max`: on a steadily rising series
    (`c = 100*exp(0.01*t)`), the `fit_final` + `forecast` max is greater than `c.max()`.
    This shows return-based forecasts aren't capped by the training range.

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_model.py -q`.
  Expected: it fails with `ModuleNotFoundError: model`.

- [ ] **Step 3: Implement `pipeline/model.py`.**
  - Features come from `np.log(close).diff()` and rolling windows; never `shift(-k)` for
    features.
  - `evaluate_symbol`:
    - Split `X, y` by `holdout_len`. Fit `make_model()` on the train rows.
    - For each holdout row t: `pred_price = close[t]*exp(pred)`,
      `naive = close[t]`, `actual = close[t+1]`.
    - `dir_acc` = mean of `sign(pred) == sign(actual_ret)` over the holdout.
    - `train_end` = date of the last train row's target, i.e. the next calendar row in
      `close`.
  - `forecast` (recursive xgboost):

    ```python
    ext = close.copy()
    for k in range(1, horizon + 1):
        r = model.predict(build_features(ext).iloc[[-1]][FEATURE_COLUMNS])[0]
        d = close.index[-1] + pd.Timedelta(days=k)
        ext.loc[d] = ext.iloc[-1] * np.exp(r)
    ```

- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/test_model.py -q`. Expected: all pass.

- [ ] **Step 5: Commit** `feat(model): return-based XGBoost with fair one-step naive comparison`.

### Task 2: Rewire `generate_insight.py`; remove the metrics path

**Files:**
- Modify: `pipeline/generate_insight.py` (rewrite)
- Delete: `pipeline/ingest_metrics.py`, `pipeline/market-price.json`,
  `pipeline/total-bitcoins.json`, `pipeline/trade-volume.json`
- Modify: `pipeline/requirements.txt` (drop `scikit-learn`, `statsmodels`, `scipy`)
- Create: `pipeline/symbols.py`, `pipeline/symbols.txt`
- Test: `tests/test_generate_insight.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `symbols.get_symbols() -> list[str]`: from `SYMBOLS` if set and non-empty, else
    `pipeline/symbols.txt` (one per line; `#` starts a comment).
  - `generate_insight.load_closes(conn, symbol) -> pd.Series`.
  - `generate_insight.write_results(conn, symbol, result: EvalResult, forecasts: dict) -> uuid.UUID`.
    It doesn't catch DB errors.
  - `generate_insight.run(conn, symbols) -> list[str]`: returns the symbols that failed.
  - `main()` exits 1 if any symbol failed.
  - Columns written to `model_training_runs`: `run_id, symbol, ds_train_end, ds_last,
    holdout_len, n_train, model_mae, naive_mae, mase, dir_acc, best_method`.
  - `insights.details` format:
    `"1-day holdout ({holdout_len} days): XGBoost MAE {model_mae:.4g}, naive MAE {naive_mae:.4g}, MASE {mase:.3f}"`.
  - `headline`: `"{symbol}: serving {best_method}; next-day forecast {price:,.4g}"`.

- [ ] **Step 1: Write failing tests:**
  - `test_get_symbols_from_file` (22 entries, `POL-USD` included, `MATIC-USD` absent).
  - `test_get_symbols_env_override`.
  - `test_write_results_propagates_db_errors`: a fake conn whose cursor's `execute` raises
    `RuntimeError`, then `pytest.raises(RuntimeError)`.
  - `test_run_collects_failures_and_skips_insufficient`: monkeypatch `load_closes`:
    - `"A"` gets a good 400-day series;
    - `"B"` gets 50 rows (skipped, not a failure);
    - `"C"` raises `ValueError`;
    - `write_results` is stubbed.
    - Then `run(...) == ["C"]`, and `"A"` was written with 30 forecasts.
  - `test_main_exits_nonzero_on_failure`: patch `get_conn` and `run` (`run` returns `["X"]`),
    then `pytest.raises(SystemExit)` with code 1.

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_generate_insight.py -q`.
  Expected: FAIL.

- [ ] **Step 3: Implement.**
  - `load_closes` queries `SELECT ds, close FROM public.price_daily WHERE symbol=%s ORDER BY ds`.
  - It applies `TRAIN_WINDOW_DAYS` (default 1095, 0 means all) by date, then
    `clean_closes`.
  - `ingest.py`'s `get_symbols` is replaced by an import from `symbols.py` in Task 3.
  - Delete the 4 files, trim the requirements.

- [ ] **Step 4: Run** `venv/bin/python -m pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit**
  `feat(pipeline): serve model only if it beats naive; fail loudly; drop static BTC metrics`.

### Task 3: Ingest fixes (Kraken naming, 404 fallback, exit code)

**Files:**
- Modify: `pipeline/ingest.py`
- Create: `tests/fixtures/bitstamp_ohlc_btcusd.json`,
  `tests/fixtures/kraken_ohlc_xbtusd.json` (small real responses, recorded once with
  `curl`, 3 candles each)
- Test: `tests/test_ingest.py`

**Interfaces:**
- Produces:
  - `parse_bitstamp(payload: dict) -> list[dict]`.
  - `parse_kraken(payload: dict) -> list[dict]`: takes the only key in `result` other than
    `"last"`. Raises `RuntimeError` if `payload["error"]` is non-empty.
  - `fetch_recent(symbol, session) -> tuple[str, list[dict]]`: returns the source name and
    the rows. A Bitstamp 404 or 5xx falls back to Kraken.
  - `main()` exits 1 if any symbol failed.
  - Row dict keys stay `openTime, closeTime, open, high, low, close, volume`, because the
    views read `payload->>'close'`.

- [ ] **Step 1: Write failing tests:**
  - `test_parse_bitstamp_fixture`: 3 rows, `openTime` in ms, close as str.
  - `test_parse_kraken_uses_returned_key`: the fixture is keyed `XXBTZUSD`; 3 rows.
  - `test_kraken_error_payload_raises`.
  - `test_404_falls_back_to_kraken`: fake session; the Bitstamp URL returns 404 and the
    Kraken URL returns the fixture. Then `fetch_recent("BTC-USD", s)[0] == "Kraken"`.
  - `test_main_exits_nonzero_when_a_symbol_fails`.

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_ingest.py -q`. Expected: FAIL.

- [ ] **Step 3: Implement.** Refactor the existing fetch functions to use these parsers.
  Keep the backfill behavior.

- [ ] **Step 4: Run** `venv/bin/python -m pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit** `fix(ingest): Kraken key naming, 404 fallback, non-zero exit on failure`.

### Task 4: Migrations and runner; remove per-run view recreation

**Files:**
- Create: `db/migrations/001_tables.sql`, `db/migrations/002_views.sql`,
  `pipeline/migrate.py`
- Delete: `pipeline/run_etl.py`, `pipeline/transform.sql`, `pipeline/metrics.sql`
- Test: `tests/test_migrations.py`

**Interfaces:**
- Produces:
  - `migrate.apply_migrations(conn, directory: Path) -> list[str]`: returns the filenames
    newly applied.
  - `migrate.main()` connects with the `DB_*` env vars (or `DATABASE_URL`).
  - Tables:
    - `bronze_ticks(source text, symbol text, ts timestamptz, payload jsonb, ingested_at timestamptz default now(), unique(symbol, ts))`.
    - `model_training_runs` (columns from Task 2, plus `created_at timestamptz default now()`, PK `run_id uuid`).
    - `model_forecasts(run_id uuid references model_training_runs, symbol text, ds date, forecast_close double precision, forecast_method text, primary key(run_id, ds))`.
    - `insights(id bigserial pk, run_id uuid references model_training_runs, symbol, period, headline, details, created_at default now())`.
    - `schema_migrations(filename text pk, applied_at timestamptz default now())`, created
      by the runner.
  - Views in 002 are the same as the old `transform.sql`/`metrics.sql`, without the
    `bronze_daily_metrics` join. `latest_forecast_insight` keeps the columns the dashboard
    reads (`symbol, forecast_for_day, forecast_close, forecast_method, headline, details,
    created_at`). Each view gets `grant select ... to anon, authenticated`.
  - 001 creates the roles `anon` and `authenticated` (NOLOGIN) if missing. It enables RLS
    on the 4 tables and runs `revoke all on <table> from anon, authenticated`.

- [ ] **Step 1: Write failing tests** (with
  `pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), ...)`; each test uses a
  fresh schema):
  - `test_apply_twice_is_noop`: the first run returns `["001_tables.sql", "002_views.sql"]`;
    the second returns `[]`.
  - `test_anon_cannot_insert`: `set role anon; insert into bronze_ticks ...` raises
    `psycopg.errors.InsufficientPrivilege`.
  - `test_anon_can_select_views`: `set role anon; select * from symbols` works.
  - `test_failed_migration_not_recorded`: in a tmp dir, `001_ok.sql` plus `002_bad.sql`
    (`select 1/0;`). The call raises, `002_bad.sql` isn't in `schema_migrations`, and
    `001_ok.sql` is.

- [ ] **Step 2: Start a local Postgres and run the tests.**

  ```bash
  initdb -D "$CLAUDE_JOB_DIR/tmp/pg" -U postgres
  pg_ctl -D "$CLAUDE_JOB_DIR/tmp/pg" -o "-p 54329" -l "$CLAUDE_JOB_DIR/tmp/pg.log" start
  ```

  Run `DATABASE_URL=postgresql://postgres@localhost:54329/postgres venv/bin/python -m pytest tests/test_migrations.py -q`.
  Expected: FAIL (no module `migrate`).

- [ ] **Step 3: Implement.** The runner sorts `*.sql` by name, runs each file in a
  `conn.transaction()`, and inserts it into `schema_migrations` inside the same
  transaction.

- [ ] **Step 4: Run** the same command. Expected: all pass. Also run the end-to-end smoke
  test: migrate, insert 3 ticks with psql, then `select * from price_daily` returns rows.

- [ ] **Step 5: Commit** `feat(db): versioned migrations with RLS; views no longer recreated each run`.

### Task 5: API step order, workflows, Makefile, CI

**Files:**
- Modify: `pipeline/main.py`, `.github/workflows/pipeline.yml`,
  `.github/workflows/backfill.yml`
- Create: `.github/workflows/ci.yml`, `Makefile`
- Test: `tests/test_admin_auth.py` (add a test)

**Interfaces:**
- Produces:
  - `main.PIPELINE_STEPS = ["migrate.py", "ingest.py", "generate_insight.py"]`.
  - `run_python_script` uses `cwd=Path(__file__).parent` and `sys.executable`.
  - `/refresh-data` and `/refresh-data-sync` run `PIPELINE_STEPS` in order.

- [ ] **Step 1: Write the failing test** `test_full_pipeline_runs_steps_in_order`:
  `client.calls == PIPELINE_STEPS` after an authorized `POST /refresh-data-sync`.

- [ ] **Step 2: Run** it. Expected: FAIL.

- [ ] **Step 3: Implement.**
  - `pipeline.yml`: `name: cryptopipe-daily`, `cron: "15 0 * * *"`, `env PGSSLMODE: require`.
    It no longer sets `SYMBOLS`. Steps run `python pipeline/migrate.py`, `ingest.py`,
    `generate_insight.py`.
  - `backfill.yml`: the same steps, plus `BACKFILL_DAYS`.
  - `ci.yml`, triggered on `pull_request` and pushes to `main`. Two jobs:
    - **python** (3.11, `postgres:16` service, `DATABASE_URL` set): runs
      `pip install -r pipeline/requirements.txt -r pipeline/requirements-dev.txt` then
      `pytest -q`.
    - **dashboard** (node 20): `npm ci && npm run lint && npm run build`, with placeholder
      `NEXT_PUBLIC_SUPABASE_URL=https://example.supabase.co` and
      `NEXT_PUBLIC_SUPABASE_ANON_KEY=placeholder`.
  - `Makefile` targets: `test`, `eval` (`python scripts/evaluate.py`), `migrate`.

- [ ] **Step 4: Run** `venv/bin/python -m pytest -q`, then
  `python3 -c "import yaml,sys;[yaml.safe_load(open(f)) for f in sys.argv[1:]]" .github/workflows/*.yml`.
  Expected: pass, and the YAML parses.

- [ ] **Step 5: Commit** `ci: pytest + dashboard checks; daily cron; API runs the same steps as the cron`.

### Task 6: Offline evaluation script and committed report

**Files:**
- Create: `scripts/evaluate.py`, `reports/eval/<YYYY-MM-DD>/prices.csv`,
  `reports/eval/<YYYY-MM-DD>/summary.csv`, `reports/eval/latest.md`
- Test: `tests/test_evaluate.py`

**Interfaces:**
- Consumes: `model.evaluate_symbol`, `model.clean_closes`, `symbols.get_symbols`,
  `ingest.parse_bitstamp`.
- Produces:
  - `fetch_daily(symbol, days=1095, session) -> pd.Series`: Bitstamp `step=86400`, pages
    backward with `end`.
  - `summarize(results: dict[str, EvalResult | str]) -> pd.DataFrame`, with columns
    `symbol, model_mae, naive_mae, mase, dir_acc, best_method, n_train, holdout_len,
    train_end, last_date, note`.
  - `render_markdown(df, run_date, source_note) -> str`.
  - CLI flag `--from-csv PATH` re-runs the evaluation from the snapshot without network
    access.

- [ ] **Step 1: Write failing tests:**
  - `test_summarize_and_render`: two fake `EvalResult`s plus one `"insufficient data"`
    string. The markdown contains each symbol, the counts line
    `"XGBoost beat naive on 1 of 2 evaluated symbols"`, and the run date.
  - `test_from_csv_roundtrip` uses a tmp CSV, no network.

- [ ] **Step 2: Run** the tests. Expected: FAIL.

- [ ] **Step 3: Implement.** Then run `make eval` for real (network). It writes
  `prices.csv`, `summary.csv` and `latest.md`. Re-run with `--from-csv` and check that
  `summary.csv` is byte-identical (reproducible).

- [ ] **Step 4: Run** `venv/bin/python -m pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit** `feat(eval): offline 1-day evaluation report from Bitstamp daily history`.

### Task 7: Dashboard

**Files:**
- Modify: `dashboard/src/app/hooks/useCryptoData.ts`, `dashboard/src/app/page.tsx`

- [ ] **Step 1: Update the hook.**
  - Symbols come from `supabase.from("symbols").select("symbol").order("symbol")`.
  - The fallback list is the 22 symbols.
  - Remove the `holtwinters` case.
  - The xgboost description: `"Gradient-boosted trees predicting the next-day log return from 30 days of price-derived features; served only when it beat the naive baseline on the 1-day holdout."`
  - The features list matches `FEATURE_COLUMNS` in plain words.
  - Naive: `"Repeats the latest close. Served when XGBoost did not beat it on the 1-day holdout."`

- [ ] **Step 2: Update the page.** "Evaluation" shows `data.latestInsight?.details ?? "—"`.
  "Forecast method" reads `"1-day evaluated; days 2–30 recursive (not evaluated)"`.

- [ ] **Step 3: Run** `cd dashboard && npm run lint && npm run build`. Expected: no errors.

- [ ] **Step 4: Commit** `feat(dashboard): show stored evaluation; symbols from view`.

### Task 8: README and final verification

**Files:**
- Modify: `README.md`, `docs/phase-0-findings.md` (append a "Status after fixes" line
  per item)

- [ ] **Step 1: Rewrite the README sections.**
  - "What the code does": the new pipeline (migrate → ingest → generate).
  - "Results": the table from `reports/eval/latest.md`, with its date and data source.
  - "Fixed after the audit": one line each for #1–4, 6, 7, 9–16.
  - "Limitations": #5, #8, and "not deployed".
  - "Running it": add `make test` and `make eval`.

- [ ] **Step 2: Verify.**
  - `venv/bin/python -m pytest -q` (with `DATABASE_URL`) passes.
  - `npm run lint && npm run build` succeed.
  - Grep the README for every number and check that it appears in `reports/eval/latest.md`.

- [ ] **Step 3: Commit** `docs: README results from committed eval report; limitations reduced to scope`.
  Push the branch and open a PR (base `phase-0-cleanup` until #1 merges).
