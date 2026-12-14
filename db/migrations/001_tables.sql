-- 001: tables written by the pipeline.
--
-- Security: on Supabase the anon key ships to the browser, and new tables in `public` are
-- granted to anon/authenticated by default with RLS off. So every table here enables RLS
-- (no policies = no rows for those roles) and has their privileges revoked. The dashboard
-- reads only the views in 002, which run with the view owner's rights.

-- Supabase creates these roles; create them for plain Postgres (local dev, CI).
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    CREATE ROLE anon NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    CREATE ROLE authenticated NOLOGIN;
  END IF;
END
$$;

CREATE TABLE public.bronze_ticks (
  source      text        NOT NULL,
  symbol      text        NOT NULL,
  ts          timestamptz NOT NULL,
  payload     jsonb       NOT NULL,
  ingested_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (symbol, ts)
);

CREATE TABLE public.model_training_runs (
  run_id       uuid PRIMARY KEY,
  symbol       text             NOT NULL,
  ds_train_end date             NOT NULL,
  ds_last      date             NOT NULL,
  holdout_len  integer          NOT NULL,
  n_train      integer          NOT NULL,
  model_mae    double precision NOT NULL,
  naive_mae    double precision NOT NULL,
  mase         double precision NOT NULL,
  dir_acc      double precision NOT NULL,
  best_method  text             NOT NULL CHECK (best_method IN ('xgboost', 'naive')),
  created_at   timestamptz      NOT NULL DEFAULT now()
);
CREATE INDEX model_training_runs_symbol_created ON public.model_training_runs (symbol, created_at DESC);

CREATE TABLE public.model_forecasts (
  run_id          uuid             NOT NULL REFERENCES public.model_training_runs (run_id),
  symbol          text             NOT NULL,
  ds              date             NOT NULL,
  forecast_close  double precision NOT NULL,
  forecast_method text             NOT NULL,
  PRIMARY KEY (run_id, ds)
);

CREATE TABLE public.insights (
  id         bigserial PRIMARY KEY,
  run_id     uuid        NOT NULL REFERENCES public.model_training_runs (run_id),
  symbol     text        NOT NULL,
  period     text        NOT NULL,
  headline   text        NOT NULL,
  details    text        NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX insights_symbol_created ON public.insights (symbol, created_at DESC);

ALTER TABLE public.bronze_ticks        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.model_training_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.model_forecasts     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.insights            ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.bronze_ticks, public.model_training_runs,
              public.model_forecasts, public.insights FROM anon, authenticated;
REVOKE ALL ON SEQUENCE public.insights_id_seq FROM anon, authenticated;
