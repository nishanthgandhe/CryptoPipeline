"""Offline 1-day evaluation of the served model, from Bitstamp daily history.

    python scripts/evaluate.py                      # fetch, snapshot, evaluate
    python scripts/evaluate.py --from-csv reports/eval/<date>/prices.csv   # re-run offline

Fetching writes reports/eval/<date>/prices.csv (the snapshot). Evaluation writes
summary.csv next to the snapshot and reports/eval/latest.md. It calls
model.evaluate_symbol, the same function the daily pipeline uses to choose what it serves.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

from generate_insight import fmt_price  # noqa: E402
from ingest import HEADERS, bitstamp_pair, parse_bitstamp  # noqa: E402
from model import EvalResult, InsufficientData, evaluate_symbol  # noqa: E402
from symbols import get_symbols  # noqa: E402

DAY = 86400
DEFAULT_DAYS = 1095
OUT_DIR = ROOT / "reports" / "eval"
COLUMNS = [
    "symbol", "model_mae", "naive_mae", "mase", "dir_acc", "best_method",
    "n_train", "holdout_len", "train_end", "last_date", "note",
]


def fetch_daily(symbol: str, days: int = DEFAULT_DAYS, session=None, now: float | None = None) -> pd.Series:
    """Completed daily closes for the last `days` days, paging Bitstamp backwards."""
    session = session or requests.Session()
    end = int(now if now is not None else time.time())
    earliest = end - days * DAY
    closes: dict[int, float] = {}
    while True:
        r = session.get(
            f"https://www.bitstamp.net/api/v2/ohlc/{bitstamp_pair(symbol)}/",
            params={"step": DAY, "limit": 1000, "end": end, "exclude_current_candle": "true"},
            headers=HEADERS,
            timeout=20,
        )
        r.raise_for_status()
        rows = parse_bitstamp(r.json())
        if not rows:
            break
        for row in rows:
            closes[row["openTime"] // 1000] = float(row["close"])
        oldest = rows[0]["openTime"] // 1000
        if oldest <= earliest or oldest >= end:
            break
        end = oldest - 1
        if now is None:
            time.sleep(0.25)
    s = pd.Series(closes).sort_index()
    s.index = pd.to_datetime(s.index, unit="s")
    return s[s.index > s.index[-1] - pd.Timedelta(days=days)] if len(s) else s


def write_prices(closes: dict[str, pd.Series], path: Path) -> None:
    frames = [
        pd.DataFrame({"symbol": sym, "date": s.index.strftime("%Y-%m-%d"), "close": s.to_numpy()})
        for sym, s in closes.items()
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(frames).to_csv(path, index=False)


def read_prices(path: Path) -> dict[str, pd.Series]:
    df = pd.read_csv(path)
    return {
        sym: pd.Series(g["close"].astype(float).to_numpy(), index=pd.DatetimeIndex(pd.to_datetime(g["date"])))
        for sym, g in df.groupby("symbol", sort=False)
    }


def summarize(results: dict[str, EvalResult | str]) -> pd.DataFrame:
    rows = []
    for sym, res in results.items():
        if isinstance(res, str):
            rows.append({"symbol": sym, "note": res})
        else:
            rows.append({
                "symbol": sym, "model_mae": res.model_mae, "naive_mae": res.naive_mae,
                "mase": res.mase, "dir_acc": res.dir_acc, "best_method": res.best_method,
                "n_train": res.n_train, "holdout_len": res.holdout_len,
                "train_end": res.train_end.isoformat(), "last_date": res.last_date.isoformat(),
                "note": "",
            })
    return pd.DataFrame(rows, columns=COLUMNS)


def evaluate_all(closes: dict[str, pd.Series]) -> pd.DataFrame:
    results: dict[str, EvalResult | str] = {}
    for sym, s in closes.items():
        try:
            results[sym] = evaluate_symbol(s)
        except InsufficientData as e:
            results[sym] = f"insufficient data: {e}"
    return summarize(results)


def render_markdown(df: pd.DataFrame, run_date: date, source_note: str) -> str:
    ev = df[df["best_method"].notna()]
    beat = int((ev["mase"] < 1.0).sum())
    lines = [
        "# 1-day forecast evaluation",
        "",
        f"Generated {run_date.isoformat()} by `scripts/evaluate.py` from {source_note}.",
        "",
        "For each symbol, XGBoost predicts the next-day log return from features of past closes "
        "only. It is scored against the naive forecast (tomorrow's close = today's close) on "
        "the same holdout days (the last 10% of rows, at least 30), both forecasting one day "
        "ahead from the true previous close. MASE = XGBoost MAE / naive MAE; below 1.0 means "
        "XGBoost was more accurate. The pipeline serves XGBoost only when MASE < 1.0.",
        "",
        f"**XGBoost beat naive on {beat} of {len(ev)} evaluated symbols.** "
        f"Median MASE: {ev['mase'].median():.3f}.",
        "",
        "| Symbol | XGBoost MAE | Naive MAE | MASE | Direction correct | Served | Holdout days | Train end |",
        "|---|---:|---:|---:|---:|---|---:|---|",
    ]
    for _, r in df.iterrows():
        if pd.isna(r["best_method"]):
            lines.append(f"| {r['symbol']} | — | — | — | — | — | — | {r['note']} |")
            continue
        lines.append(
            f"| {r['symbol']} | {fmt_price(r['model_mae'])} | {fmt_price(r['naive_mae'])} | "
            f"{r['mase']:.3f} | {r['dir_acc']:.1%} | {r['best_method']} | "
            f"{int(r['holdout_len'])} | {r['train_end']} |"
        )
    lines += [
        "",
        "Only the 1-day forecast is evaluated. Days 2–30 are produced recursively and are not "
        "evaluated. This is a single holdout split, with no prediction intervals.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--days", type=int, default=DEFAULT_DAYS)
    p.add_argument("--from-csv", type=Path, help="re-run from a saved prices.csv snapshot (no network)")
    args = p.parse_args(argv)

    if args.from_csv:
        snapshot = args.from_csv.resolve()
        run_date = date.fromisoformat(snapshot.parent.name)
        closes = read_prices(snapshot)
    else:
        run_date = datetime.now(timezone.utc).date()
        snapshot = OUT_DIR / run_date.isoformat() / "prices.csv"
        session = requests.Session()
        closes = {}
        for sym in get_symbols():
            closes[sym] = fetch_daily(sym, args.days, session)
            print(f"{sym}: {len(closes[sym])} daily closes", flush=True)
        write_prices(closes, snapshot)

    df = evaluate_all(closes)
    df.to_csv(snapshot.parent / "summary.csv", index=False, float_format="%.6g")
    source = (
        f"Bitstamp daily candles (`{snapshot.relative_to(ROOT)}`, up to {args.days} days per symbol)"
    )
    (OUT_DIR / "latest.md").write_text(render_markdown(df, run_date, source))
    print(f"wrote {snapshot.parent / 'summary.csv'} and {OUT_DIR / 'latest.md'}")


if __name__ == "__main__":
    main()
