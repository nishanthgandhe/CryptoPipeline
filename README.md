# CryptoPipeline (archived)

> **Status: archived Summer 2025 project. The deployment is offline.**
> The database, backend host and scheduled job are no longer running, so nothing here is live.
> This project is being replaced by a new forecasting platform: **[link coming soon](#)**.

CryptoPipeline pulled hourly crypto prices from Bitstamp into Postgres (Supabase), rolled them
up to daily closes with SQL views, trained one model per symbol, and stored 1–30 day price
forecasts. A Next.js dashboard showed the price history and the stored forecasts.

The forecasts were **not reliably evaluated**. See [Known limitations](#known-limitations)
before you read anything into them.

![Dashboard screenshot](image.png)
*The dashboard in Summer 2025. Some text in this screenshot, such as "AI-driven" and
"2+ years of historical data with technical indicators", and the Refresh button, has since
been removed because the code did not back it up.*

## What the code does

| Step | File | What it does |
|------|------|--------------|
| Ingest prices | `pipeline/ingest.py` | Fetches the latest 300 hourly OHLC candles per symbol from Bitstamp and upserts them into `bronze_ticks` as JSON. With `BACKFILL_DAYS > 0` it pages further back. On a non-404 Bitstamp error it tries Kraken. |
| Ingest BTC metrics | `pipeline/ingest_metrics.py` | Loads three static blockchain.com exports (`pipeline/market-price.json`, `total-bitcoins.json`, `trade-volume.json`) into `bronze_daily_metrics`. BTC only. |
| Transform | `pipeline/run_etl.py` + `transform.sql`, `metrics.sql` | Drops and recreates the views on every run: `silver_prices`, then `price_daily` (last hourly close of each UTC day), `gold_daily_metrics`, `symbols`, `price_last_120d`, `latest_spot`, `latest_forecasts_all`, `latest_forecast_insight`. |
| Train and forecast | `pipeline/generate_insight.py` | Per symbol: holds out the last 10% (at least 14 days) and compares XGBoost (or Holt-Winters when there's too little data) against a naive baseline. It picks a model, forecasts 1–30 days ahead and writes to `model_training_runs`, `model_forecasts` and `insights`. |
| Schedule | `.github/workflows/pipeline.yml` | Ran the four steps **hourly** on GitHub Actions. GitHub has since disabled it for inactivity. `backfill.yml` is the same pipeline with a manual `days` input. |
| Admin API | `pipeline/main.py` | A FastAPI app whose POST routes run the scripts as subprocesses. It does **not** serve forecasts. It was deployed on Railway, which is now offline. |
| Dashboard | `dashboard/` | Next.js 15 + Recharts. It reads the Supabase views directly with the public anon key: 120-day price chart with a 7-day moving average, a 1–30 day forecast slider, and the model name and features. |

### Models in `generate_insight.py`

- **XGBoost, BTC:** a 14-day window of close, trade volume, total supply, daily % change,
  3d and 7d momentum, 7d volatility, price / 7d SMA, and volume % change. All features are
  min-max scaled. This branch runs for any symbol with volume data, and only BTC has it.
- **XGBoost, all other symbols:** a 14-day window of price-only features: % changes, momentum,
  price/SMA ratios, volatility and 5-day range position.
- **Holt-Winters:** additive trend plus 7-day seasonality with fixed smoothing parameters.
  In practice it only runs when the price-only XGBoost path raises an error. The "fewer than
  44 rows" fallback can't trigger, because symbols with fewer than 60 daily closes are
  skipped first.
- **Naive:** repeats the last close.
- **30-day forecasts:** recursive. Each predicted close is fed back in as the next input.

No other technical indicators are computed. That includes RSI, MACD, Bollinger Bands, ADX,
Stochastic, Williams %R, OBV and ATR. There is no hyperparameter search, cross-validation,
parallel training, or confidence/prediction interval.

### Symbols

The workflows list 30 symbols. Some of them never produced data (see limitations).

## Known limitations

**Evaluation and modeling (`pipeline/generate_insight.py`)**

1. **XGBoost was accepted even when it was worse than naive.** It is chosen if its holdout
   MAE is below `naive_mae * 1.35` (multivariate branch) or `* 1.40` (price-only branch). So
   a model up to 35–40% worse than the baseline could still be served.
2. **The naive comparison is unfair.** XGBoost makes one-step-ahead predictions using the
   true lagged values. The naive baseline is one fixed price from just before the holdout,
   which makes it a 1- to `holdout_len`-step forecast.
3. **The multivariate branch is off by one day.** `create_supervised_dataset` builds targets
   for rows `look_back … len-2`, but they are compared against `df['close'][-holdout_len:]`
   (rows `len-holdout_len … len-1`). Predictions are scored against the next day's price.
4. **Leakage.** `MinMaxScaler` is fit on the full series, including the holdout.
5. **The 30-day forecasts are never evaluated.** They are made recursively. Every non-price
   feature is frozen at its last observed value, and only one-step error is measured, even
   though the dashboard shows 1–30 days.
6. **The tree models predict price levels.** Gradient-boosted trees can't output values
   above the training range, so they can't forecast a new high.
7. **The Holt-Winters branch forecasts from a stale point.** The final model is fit on the
   training split only, so its "next day" forecast starts at the end of training, at least
   14 days before the latest data. When naive wins in that branch, it also repeats the last
   training close, not the latest close.
8. **Single holdout split.** There is no walk-forward or rolling evaluation, and no
   prediction intervals.

**Data**

9. **The BTC metrics data is static and ends in August 2025.** The three JSON files are
   one-off exports. `trade-volume.json` only covers 2024-08-21 to 2025-08-20, and
   `total-bitcoins.json` ends on 2025-08-14. The "multivariate" BTC model forward- and
   back-fills the gaps, so outside that window its volume and supply features are constants.
   `market-price.json` starts in 2009 with zero prices.
10. **Several listed symbols were never ingested.** Bitstamp returns 404 for MATIC (renamed
    to POL), XMR, FIL, MKR and STX. `ingest.py` skips a symbol on 404 instead of falling
    back to Kraken. In a December 2026 check, ATOM, ETC, APT and SNX were listed on Bitstamp
    but had almost no trades and frozen prices.
11. **The Kraken fallback is broken for older pairs.** Kraken keys its response by names
    like `XXBTZUSD`, while the code looks up `XBTUSD`.

**Engineering**

12. Errors are often printed and swallowed. For example, `write_results_to_db` and
    `ingest_metrics.py` log the failure and exit 0.
13. The table definitions (DDL) are not in the repo. Only the views are.
14. An hourly job produced daily forecasts. `run_etl.py` recreates every view on each run.
15. `pipeline/main.py` assumes Railway's `/app` working directory and skips
    `ingest_metrics.py` and `run_etl.py`.
16. The only automated tests cover the admin-route auth (`tests/`). There is no CI.

More detail, including notes for the replacement project, is in
[`docs/phase-0-findings.md`](docs/phase-0-findings.md).

## Admin API auth

The POST routes in `pipeline/main.py` (`/refresh-data`, `/refresh-data-sync`, `/ingest-only`,
`/generate-forecasts`) require `Authorization: Bearer $ADMIN_TOKEN`:

- If `ADMIN_TOKEN` is unset or empty, they return **503**.
- If the token is missing or wrong, they return **401**.

The dashboard's refresh button and its `/api/refresh-data` proxy were removed. See
[`docs/decisions/001-remove-dashboard-refresh.md`](docs/decisions/001-remove-dashboard-refresh.md).

## Running it

You need a Postgres database with the tables the scripts write to. Their schema is not
in the repo (limitation 13).

```bash
python3.11 -m venv venv && source venv/bin/activate
pip install -r pipeline/requirements.txt -r pipeline/requirements-dev.txt
cp .env.example .env          # fill in DB_* values

python pipeline/ingest.py
python pipeline/ingest_metrics.py
python pipeline/run_etl.py
python pipeline/generate_insight.py

pytest                        # admin-route auth tests; no database needed

cd dashboard && cp .env.example .env.local && npm install && npm run dev
```

## License

MIT. See [LICENSE](LICENSE).
