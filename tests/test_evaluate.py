"""Tests for scripts/evaluate.py (no network)."""
from datetime import date

import numpy as np
import pandas as pd

import evaluate
from model import EvalResult


ENV = {"Python": "3.13.5", "xgboost": "3.4.1", "numpy": "2.5.5", "pandas": "3.1.2"}


def res(mase, p, method, reason, holdout=100):
    return EvalResult(
        model_mae=mase * 10, naive_mae=10.0, mase=mase, dm_stat=-1.0, dm_pvalue=p,
        dir_acc=0.5, best_method=method, reason=reason, n_train=900, holdout_len=holdout,
        train_end=date(2026, 9, 1), last_date=date(2026, 12, 12),
    )


def test_summarize_and_render():
    results = {
        "AAA-USD": res(0.90, 0.01, "xgboost", "significantly beats naive"),
        "BBB-USD": res(0.98, 0.30, "naive", "not significant"),
        "CCC-USD": res(1.10, 0.95, "naive", "naive as accurate or better"),
        "DDD-USD": "insufficient data",
    }
    df = evaluate.summarize(results)
    assert list(df["symbol"]) == ["AAA-USD", "BBB-USD", "CCC-USD", "DDD-USD"]
    assert list(df.columns) == [
        "symbol", "model_mae", "naive_mae", "mase", "dm_stat", "dm_pvalue", "dir_acc",
        "best_method", "reason", "n_train", "holdout_len", "train_end", "last_date", "note",
    ]
    md = evaluate.render_markdown(df, date(2026, 12, 13), "Bitstamp daily candles", ENV)
    for sym in results:
        assert sym in md
    assert "XGBoost significantly beat naive on 1 of 3 evaluated symbols" in md
    assert "MASE was below 1.0 for 2 of them, and XGBoost is served for 1." in md
    assert "| 0.900 | 0.010 |" in md and "not significant" in md
    assert "2026-12-13" in md and "Bitstamp daily candles" in md
    assert "Python 3.13.5, xgboost 3.4.1, numpy 2.5.5, pandas 3.1.2" in md


def test_render_headline_when_nothing_is_significant():
    results = {
        "AAA-USD": res(0.98, 0.30, "naive", "not significant"),
        "BBB-USD": res(0.95, 0.30, "naive", "insufficient holdout", holdout=30),
        "CCC-USD": res(1.10, 0.95, "naive", "naive as accurate or better"),
    }
    md = evaluate.render_markdown(evaluate.summarize(results), date(2026, 12, 13), "x", ENV)
    assert "**No symbol significantly beat naive**" in md
    assert "MASE was below 1.0 for 2 of them, and XGBoost is served for 0." in md
    assert "insufficient holdout" in md


def test_environment_lists_the_pinned_libraries():
    env = evaluate.environment()
    assert list(env)[:4] == ["Python", "xgboost", "numpy", "pandas"]
    assert all(isinstance(v, str) and v for v in env.values())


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
