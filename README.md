# CryptoPipeline

> **Status:** Summer 2025 project, revised in December 2026. It is archived, and the
> deployment (database, scheduler, dashboard data) is offline. The code, tests and evaluation
> all run locally.

CryptoPipeline is a daily forecasting pipeline for 22 crypto assets:

1. It ingests hourly prices from Bitstamp (with Kraken as a fallback) into Postgres.
2. It rolls them up to daily closes with SQL views.
3. It evaluates a gradient-boosted model against a naive baseline, and serves whichever one
   wins.
4. It stores the 1–30 day forecasts for a Next.js dashboard.

The headline result comes from a committed, reproducible evaluation: on the 1-day horizon,
**XGBoost did not beat the naive "tomorrow = today" forecast for any of the 22 assets**. The
pipeline's selection rule therefore serves the naive forecast everywhere. See
[Results](#results).

![Dashboard screenshot](image.png)
*The dashboard in Summer 2025. Some text in this screenshot, such as "AI-driven" and
"2+ years of historical data with technical indicators", and the Refresh button, has since
been removed because the code did not back it up.*

## How it works

| Step | File | What it does |
|------|------|--------------|
| Schema | `pipeline/migrate.py`, `db/migrations/` | Applies numbered SQL migrations once each, in order, and records them in `schema_migrations`. Tables have Row Level Security on and no access for the public `anon` role. The dashboard reads only views. |
| Ingest | `pipeline/ingest.py` | Upserts the latest 300 hourly candles per symbol into `bronze_ticks`. Falls back to Kraken if Bitstamp fails, including a 404. `BACKFILL_DAYS` pages further back. |
| Daily closes | `db/migrations/002_views.sql` | `price_daily` takes the close of the last hourly candle of each UTC day. Other views feed the dashboard. |
| Evaluate and forecast | `pipeline/model.py`, `pipeline/generate_insight.py` | For each symbol: evaluate XGBoost against naive, serve XGBoost only if it wins, forecast 30 days, and write the run, forecasts and summary in one transaction. |
| Symbols | `pipeline/symbols.txt` | The 22 symbols. Overridable with `SYMBOLS`. |
| Schedule | `.github/workflows/pipeline.yml` | Daily at 00:15 UTC: migrate → ingest → forecast. Disabled while the database is offline. |
| Admin API | `pipeline/main.py` | FastAPI routes that run the same three steps. They require `Authorization: Bearer $ADMIN_TOKEN`: 503 if no token is configured, 401 if it's missing or wrong. |
| Dashboard | `dashboard/` | Next.js + Recharts. Shows the 120-day price chart, the 1–30 day forecast, and the stored evaluation for the served model. |
| Evaluation | `scripts/evaluate.py` | Runs the same `model.evaluate_symbol` on Bitstamp daily history and writes `reports/eval/`. |

### The model

`pipeline/model.py` has no database or network code. It is shared by the pipeline and the
evaluation script.

- **Target:** the next-day log return, `log(close[t+1] / close[t])`. Forecasts are converted
  back to price, so a new all-time high can be predicted.
- **Features:** computed only from closes up to and including day t:
  - daily log returns for the last 14 days;
  - the mean and standard deviation of returns over 7, 14 and 30 days;
  - close / moving average over 5, 10 and 20 days;
  - the position within the 5-day range.
  - No scaling, since trees don't need it.
- **Evaluation:**
  - The last 10% of days (at least 30) are held out.
  - XGBoost and naive both forecast one day ahead from the true previous close, on the same
    days.
  - MASE = XGBoost MAE / naive MAE.
- **Selection:** XGBoost is served only if MASE < 1.0. Otherwise the naive forecast is served
  and labelled as naive.
- **Forecast:** the served model is refit on all the data. Day 1 is the evaluated forecast;
  days 2–30 are recursive.

## Results

Generated 2026-12-14 by `scripts/evaluate.py` (`make eval`), from up to 1,095 days of
Bitstamp daily closes per symbol. The full per-symbol table is in
[`reports/eval/latest.md`](reports/eval/latest.md), and the data snapshot is in
`reports/eval/2026-12-14/`. Re-running from the snapshot gives byte-identical output.

- **XGBoost beat naive on 0 of 22 evaluated symbols.**
- Median MASE: **1.052**, meaning XGBoost's 1-day error was about 5% higher than naive's.
- The best symbols were close to a tie: TRX 1.008, LINK 1.012, INJ 1.016.
- The worst was ETH at 1.202.

This is consistent with daily crypto prices behaving close to a random walk: price history
alone wasn't enough to beat "tomorrow = today". The pipeline's job is to show that honestly
rather than serve a model that loses. The original 2025 version did the opposite: it
accepted XGBoost when it was up to 40% worse than naive.

## Limitations

- **Only the 1-day forecast is evaluated.** Days 2–30 are recursive and have not been
  scored.
- **There's a single holdout split** (the last 10% of days) and no prediction intervals.
  Walk-forward evaluation would be the next step.
- **Not deployed.** The Supabase database and scheduled job are offline, so the live
  dashboard has no data.

## Running it

```bash
python3.11 -m venv venv && source venv/bin/activate
pip install -r pipeline/requirements.txt -r pipeline/requirements-dev.txt

make test     # pytest; set DATABASE_URL to a Postgres superuser URL to include the DB tests
make eval     # fetch Bitstamp history and write reports/eval/
python scripts/evaluate.py --from-csv reports/eval/2026-12-14/prices.csv   # re-run offline

# Full pipeline against your own Postgres
cp .env.example .env          # fill in DB_* (or set DATABASE_URL)
make migrate
python pipeline/ingest.py
python pipeline/generate_insight.py

cd dashboard && cp .env.example .env.local && npm install && npm run dev
```

## License

MIT. See [LICENSE](LICENSE).
