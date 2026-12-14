-- 002: read-only views for the dashboard (formerly pipeline/transform.sql + metrics.sql,
-- which were dropped and recreated on every run). The BTC metrics join is gone.

CREATE VIEW public.silver_prices AS
SELECT
  symbol,
  ts,
  (payload->>'open')::numeric   AS open,
  (payload->>'high')::numeric   AS high,
  (payload->>'low')::numeric    AS low,
  (payload->>'close')::numeric  AS close,
  (payload->>'volume')::numeric AS volume
FROM public.bronze_ticks
WHERE source = 'crypto';

-- Daily close = close of the last hourly candle that opened on that UTC day.
CREATE VIEW public.price_daily AS
WITH ranked AS (
  SELECT
    symbol,
    (ts AT TIME ZONE 'utc')::date AS ds,
    close,
    row_number() OVER (PARTITION BY symbol, (ts AT TIME ZONE 'utc')::date ORDER BY ts DESC) AS rn
  FROM public.silver_prices
)
SELECT symbol, ds, close FROM ranked WHERE rn = 1;

CREATE VIEW public.gold_daily_metrics AS
SELECT
  symbol,
  ds,
  close,
  close / lag(close) OVER (PARTITION BY symbol ORDER BY ds) - 1.0 AS ret_1d,
  avg(close) OVER (PARTITION BY symbol ORDER BY ds ROWS BETWEEN 6 PRECEDING AND CURRENT ROW) AS ma_7d
FROM public.price_daily;

CREATE VIEW public.symbols AS
SELECT symbol
FROM public.price_daily
WHERE close IS NOT NULL
GROUP BY symbol
HAVING count(*) >= 60;

CREATE VIEW public.price_last_120d AS
SELECT symbol, ds, close, ma_7d AS ma_7
FROM public.gold_daily_metrics
WHERE ds >= current_date - interval '120 days' AND close IS NOT NULL;

CREATE VIEW public.latest_spot AS
SELECT DISTINCT ON (symbol) symbol, ts, close
FROM public.silver_prices
ORDER BY symbol, ts DESC;

CREATE VIEW public.latest_forecasts_all AS
WITH latest AS (
  SELECT DISTINCT ON (symbol) run_id, symbol, created_at
  FROM public.model_training_runs
  ORDER BY symbol, created_at DESC
)
SELECT f.symbol, f.ds, f.forecast_close, f.forecast_method, l.created_at
FROM latest l
JOIN public.model_forecasts f ON f.run_id = l.run_id;

CREATE VIEW public.latest_forecast_insight AS
WITH latest AS (
  SELECT DISTINCT ON (symbol) run_id, symbol, headline, details, created_at
  FROM public.insights
  ORDER BY symbol, created_at DESC
),
first_day AS (
  SELECT run_id, min(ds) AS ds FROM public.model_forecasts GROUP BY run_id
)
SELECT
  l.symbol,
  f.ds AS forecast_for_day,
  f.forecast_close,
  f.forecast_method,
  l.headline,
  l.details,
  l.created_at
FROM latest l
JOIN first_day fd ON fd.run_id = l.run_id
JOIN public.model_forecasts f ON f.run_id = l.run_id AND f.ds = fd.ds;

-- Supabase's default privileges grant ALL on new views to anon/authenticated, and simple
-- views such as silver_prices are auto-updatable (they run with the owner's rights, which
-- bypass RLS). Revoke everything first, then allow reads only.
REVOKE ALL ON public.silver_prices, public.price_daily, public.gold_daily_metrics,
              public.symbols, public.price_last_120d, public.latest_spot,
              public.latest_forecasts_all, public.latest_forecast_insight
  FROM anon, authenticated;

GRANT SELECT ON public.silver_prices, public.price_daily, public.gold_daily_metrics,
                public.symbols, public.price_last_120d, public.latest_spot,
                public.latest_forecasts_all, public.latest_forecast_insight
  TO anon, authenticated;
