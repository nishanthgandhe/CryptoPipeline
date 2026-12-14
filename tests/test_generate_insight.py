"""Tests for pipeline/generate_insight.py and pipeline/symbols.py (no database needed)."""
import contextlib
from datetime import date

import numpy as np
import pandas as pd
import pytest

import generate_insight as gi
import symbols
from model import EvalResult

HEALTHY_22 = {
    "BTC-USD", "ETH-USD", "XRP-USD", "LTC-USD", "BCH-USD", "LINK-USD", "ADA-USD", "XLM-USD",
    "SOL-USD", "DOT-USD", "DOGE-USD", "AVAX-USD", "TRX-USD", "ALGO-USD", "ICP-USD", "NEAR-USD",
    "HBAR-USD", "UNI-USD", "AAVE-USD", "INJ-USD", "GRT-USD", "POL-USD",
}


TODAY = date(2026, 12, 14)


def series(n, seed=0, end=date(2026, 12, 13)):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(end=pd.Timestamp(end), periods=n, freq="D")
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.03, n))), index=idx)


class FakeCursor:
    def __init__(self, log, fail):
        self.log, self.fail = log, fail

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        if self.fail:
            raise RuntimeError("db down")
        self.log.append((sql, params))

    def executemany(self, sql, rows):
        self.log.append((sql, list(rows)))


class FakeConn:
    def __init__(self, fail=False):
        self.log, self.fail = [], fail

    def cursor(self):
        return FakeCursor(self.log, self.fail)

    def transaction(self):
        return contextlib.nullcontext()


RESULT = EvalResult(
    model_mae=1234.5, naive_mae=1300.25, mase=0.9494, dm_stat=-2.4, dm_pvalue=0.0091,
    dir_acc=0.52, best_method="xgboost", reason="significantly beats naive",
    n_train=900, holdout_len=100, train_end=date(2026, 9, 1), last_date=date(2026, 12, 12),
)


def test_get_symbols_from_file(monkeypatch):
    monkeypatch.delenv("SYMBOLS", raising=False)
    syms = symbols.get_symbols()
    assert set(syms) == HEALTHY_22 and len(syms) == 22
    assert "MATIC-USD" not in syms


def test_get_symbols_env_override(monkeypatch):
    monkeypatch.setenv("SYMBOLS", " BTC-USD, ETH-USD ,")
    assert symbols.get_symbols() == ["BTC-USD", "ETH-USD"]
    monkeypatch.setenv("SYMBOLS", "  ")
    assert len(symbols.get_symbols()) == 22


def test_write_results_propagates_db_errors():
    with pytest.raises(RuntimeError):
        gi.write_results(FakeConn(fail=True), "BTC-USD", RESULT, {date(2026, 12, 13): 1.0})


def test_write_results_columns_and_text():
    conn = FakeConn()
    fc = {date(2026, 12, 13): 101882.15, date(2026, 12, 14): 101000.0}
    run_id = gi.write_results(conn, "BTC-USD", RESULT, fc)
    run_sql, run_params = conn.log[0]
    for col in ("ds_train_end", "ds_last", "holdout_len", "n_train", "model_mae",
                "naive_mae", "mase", "dir_acc", "best_method"):
        assert col in run_sql
    assert run_params[0] == run_id and "xgboost" in run_params
    fc_sql, fc_rows = conn.log[1]
    assert len(fc_rows) == 2 and fc_rows[0][3] == 101882.15
    _, ins_params = conn.log[2]
    assert "BTC-USD: serving xgboost; next-day forecast 101,882.15" in ins_params
    assert (
        "1-day holdout (100 days): XGBoost MAE 1,234.50, naive MAE 1,300.25, MASE 0.949, "
        "DM p = 0.009. Serving xgboost: significantly beats naive."
        in ins_params
    )


def test_fmt_price():
    assert gi.fmt_price(101882.149) == "101,882.15"
    assert gi.fmt_price(0.0141345) == "0.01413"


def test_run_collects_failures_and_skips_insufficient(monkeypatch):
    def fake_load(conn, sym):
        if sym == "C":
            raise ValueError("bad data")
        return series(400) if sym == "A" else series(50)

    written = {}
    monkeypatch.setattr(gi, "load_closes", fake_load)
    monkeypatch.setattr(gi, "write_results", lambda conn, sym, res, fc: written.setdefault(sym, (res, fc)))
    assert gi.run(object(), ["A", "B", "C"], today=TODAY) == ["C"]
    assert set(written) == {"A"}
    res, fc = written["A"]
    assert len(fc) == 30 and res.best_method in ("xgboost", "naive")


def test_main_exits_nonzero_on_failure(monkeypatch):
    class Ctx:
        def __enter__(self):
            return object()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(gi, "get_conn", lambda: Ctx())
    monkeypatch.setattr(gi, "run", lambda conn, syms: ["X"])
    with pytest.raises(SystemExit) as e:
        gi.main()
    assert e.value.code == 1


def test_run_rejects_stale_symbols(monkeypatch):
    written = []
    monkeypatch.setattr(gi, "load_closes", lambda conn, sym: series(400, end=date(2026, 12, 1)))
    monkeypatch.setattr(gi, "write_results", lambda *a: written.append(a))
    assert gi.run(object(), ["OLD-USD"], today=TODAY) == ["OLD-USD"]
    assert written == []
