"""Tests for scripts/evaluate.py (no network)."""
from datetime import date

import numpy as np
import pandas as pd

import evaluate
from model import EvalResult


def res(mase, method):
    return EvalResult(
        model_mae=mase * 10, naive_mae=10.0, mase=mase, dir_acc=0.5, best_method=method,
        n_train=900, holdout_len=100, train_end=date(2026, 9, 1), last_date=date(2026, 12, 12),
    )


def test_summarize_and_render():
    results = {"AAA-USD": res(0.95, "xgboost"), "BBB-USD": res(1.10, "naive"), "CCC-USD": "insufficient data"}
    df = evaluate.summarize(results)
    assert list(df["symbol"]) == ["AAA-USD", "BBB-USD", "CCC-USD"]
    assert list(df.columns) == [
        "symbol", "model_mae", "naive_mae", "mase", "dir_acc", "best_method",
        "n_train", "holdout_len", "train_end", "last_date", "note",
    ]
    md = evaluate.render_markdown(df, date(2026, 12, 13), "Bitstamp daily candles")
    for sym in results:
        assert sym in md
    assert "XGBoost beat naive on 1 of 2 evaluated symbols" in md
    assert "2026-12-13" in md and "Bitstamp daily candles" in md


def test_from_csv_roundtrip(tmp_path):
    rng = np.random.default_rng(1)
    idx = pd.date_range("2024-01-01", periods=400, freq="D")
    closes = {
        "AAA-USD": pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.03, 400))), index=idx),
        "BBB-USD": pd.Series(5 * np.exp(np.cumsum(rng.normal(0, 0.05, 120))), index=idx[:120]),
    }
    csv = tmp_path / "prices.csv"
    evaluate.write_prices(closes, csv)
    loaded = evaluate.read_prices(csv)
    assert set(loaded) == set(closes)
    pd.testing.assert_series_equal(loaded["AAA-USD"], closes["AAA-USD"], check_names=False, check_freq=False)

    df = evaluate.evaluate_all(loaded)
    row_b = df.set_index("symbol").loc["BBB-USD"]
    assert row_b["note"].startswith("insufficient data")
    assert df.set_index("symbol").loc["AAA-USD", "best_method"] in ("xgboost", "naive")


def test_fetch_daily_pages_back_without_network():
    day = 86400

    class Resp:
        def __init__(self, ts_list):
            self.ts_list = ts_list
            self.status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            ohlc = [{"timestamp": str(t), "open": "1", "high": "1", "low": "1", "close": str(t // day), "volume": "1"}
                    for t in self.ts_list]
            return {"data": {"ohlc": ohlc}}

    class Session:
        def __init__(self):
            self.calls = 0

        def get(self, url, params, **kw):
            self.calls += 1
            end = params["end"] - params["end"] % day
            start = max(end - (params["limit"] - 1) * day, 1_700_000_000 - 1_700_000_000 % day)
            return Resp(list(range(start, end + 1, day)))

    s = Session()
    out = evaluate.fetch_daily("BTC-USD", days=1500, session=s, now=1_800_000_000)
    assert s.calls >= 2
    assert out.index.is_monotonic_increasing and not out.index.duplicated().any()
    assert len(out) <= 1500
    assert (out.index[1:] - out.index[:-1]).max() == pd.Timedelta(days=1)
