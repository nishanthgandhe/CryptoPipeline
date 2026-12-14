"""Evaluate, select and forecast each symbol, then store the results.

For each symbol: load daily closes from `price_daily`, evaluate XGBoost against the naive
baseline on a 1-day holdout (pipeline/model.py), serve XGBoost only if it significantly
beats naive (MASE < 1, Diebold-Mariano p < 0.05, at least 60 holdout days),
forecast 30 days and write the run, forecasts and insight in one transaction.

A symbol with too little data is skipped with a warning. Any other error is logged, the
remaining symbols still run, and the script exits 1 so the scheduled job shows as failed.
"""
from __future__ import annotations

import logging
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

from model import EvalResult, InsufficientData, evaluate_symbol, fit_final, forecast
from symbols import get_symbols

log = logging.getLogger("generate_insight")


def get_conn() -> psycopg.Connection:
    url = os.getenv("DATABASE_URL")
    if url:
        return psycopg.connect(url, row_factory=dict_row, autocommit=True)
    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "postgres"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASS"],
        row_factory=dict_row,
        autocommit=True,
    )


def load_closes(conn, symbol: str) -> pd.Series:
    """Completed daily closes (today's unfinished UTC day excluded), limited to the last
    TRAIN_WINDOW_DAYS (default 1095; 0 = all)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ds, close FROM public.price_daily"
            " WHERE symbol = %s AND ds < (now() AT TIME ZONE 'utc')::date ORDER BY ds",
            (symbol,),
        )
        rows = cur.fetchall()
    if not rows:
        return pd.Series(dtype=float)
    s = pd.Series(
        [float(r["close"]) for r in rows], index=pd.DatetimeIndex([r["ds"] for r in rows])
    )
    window = int(os.getenv("TRAIN_WINDOW_DAYS", "1095"))
    if window > 0:
        s = s[s.index > s.index[-1] - pd.Timedelta(days=window)]
    return s


def fmt_price(x: float) -> str:
    return f"{x:,.2f}" if abs(x) >= 1 else f"{x:.4g}"


def fmt_pvalue(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def write_results(conn, symbol: str, result: EvalResult, forecasts: dict[date, float]) -> uuid.UUID:
    """Write the run, its forecasts and the insight atomically. DB errors propagate."""
    run_id = uuid.uuid4()
    first_day = min(forecasts)
    headline = f"{symbol}: serving {result.best_method}; next-day forecast {fmt_price(forecasts[first_day])}"
    details = (
        f"1-day holdout ({result.holdout_len} days): XGBoost MAE {fmt_price(result.model_mae)}, "
        f"naive MAE {fmt_price(result.naive_mae)}, MASE {result.mase:.3f}, "
        f"DM p = {fmt_pvalue(result.dm_pvalue)}. Serving {result.best_method}: {result.reason}."
    )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.model_training_runs
              (run_id, symbol, ds_train_end, ds_last, holdout_len, n_train,
               model_mae, naive_mae, mase, dir_acc, best_method)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id, symbol, result.train_end, result.last_date, result.holdout_len,
                result.n_train, result.model_mae, result.naive_mae, result.mase,
                result.dir_acc, result.best_method,
            ),
        )
        cur.executemany(
            """
            INSERT INTO public.model_forecasts (run_id, symbol, ds, forecast_close, forecast_method)
            VALUES (%s, %s, %s, %s, %s)
            """,
            [(run_id, symbol, d, v, result.best_method) for d, v in sorted(forecasts.items())],
        )
        cur.execute(
            """
            INSERT INTO public.insights (run_id, symbol, period, headline, details)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (run_id, symbol, "daily", headline, details),
        )
    return run_id


def run(conn, symbols: list[str], today: date | None = None) -> list[str]:
    """Process every symbol; return the ones that failed.

    A symbol whose latest close is older than yesterday (UTC) is stale: forecasting from it
    would label past dates as "next day", so it counts as a failure and nothing is written.
    """
    today = today or datetime.now(timezone.utc).date()
    failed: list[str] = []
    for symbol in symbols:
        try:
            close = load_closes(conn, symbol)
            if len(close) and close.index[-1].date() < today - timedelta(days=1):
                log.error("[%s] stale: latest close is %s", symbol, close.index[-1].date())
                failed.append(symbol)
                continue
            try:
                result = evaluate_symbol(close)
            except InsufficientData as e:
                log.warning("[%s] skipped: %s", symbol, e)
                continue
            if result.best_method == "xgboost":
                fc = forecast(close, "xgboost", fit_final(close))
            else:
                fc = forecast(close, "naive")
            write_results(conn, symbol, result, fc)
            log.info(
                "[%s] serving %s: %s (MASE %.3f, DM p %.3f, holdout %d days)",
                symbol, result.best_method, result.reason, result.mase, result.dm_pvalue,
                result.holdout_len,
            )
        except Exception:
            log.exception("[%s] failed", symbol)
            failed.append(symbol)
    return failed


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv()
    with get_conn() as conn:
        failed = run(conn, get_symbols())
    if failed:
        log.error("failed symbols: %s", ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
