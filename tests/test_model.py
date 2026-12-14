"""Tests for pipeline/model.py: features, target, split, evaluation, forecasting."""
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

import model
from model import (
    FEATURE_COLUMNS,
    MIN_ROWS,
    EvalResult,
    InsufficientData,
    build_features,
    build_target,
    choose_method,
    clean_closes,
    evaluate_symbol,
    fit_final,
    forecast,
    holdout_len,
    make_dataset,
)

# Rows lost to the longest feature window (30-day return stats need 31 closes) plus the
# final row, whose next-day target is unknown.
LOST_ROWS = 31


def random_walk(n: int, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0, 0.03, size=n)
    idx = pd.date_range("2023-01-01", periods=n, freq="D")
    return pd.Series(100 * np.exp(np.cumsum(r)), index=idx, name="close")


def test_features_have_no_lookahead():
    c = random_walk(400)
    t = c.index[250]
    perturbed = c.copy()
    perturbed.loc[perturbed.index > t] *= 2.0
    before = build_features(c).loc[:t]
    after = build_features(perturbed).loc[:t]
    pd.testing.assert_frame_equal(before, after)


def test_feature_columns_are_exactly_the_declared_ones():
    assert list(build_features(random_walk(100)).columns) == FEATURE_COLUMNS


def test_target_alignment():
    c = random_walk(100)
    y = build_target(c)
    for i in (0, 10, 98):
        assert y.iloc[i] == pytest.approx(np.log(c.iloc[i + 1] / c.iloc[i]))
    assert np.isnan(y.iloc[-1])


def test_holdout_len():
    assert holdout_len(200) == 30
    assert holdout_len(1000) == 100


def test_train_and_holdout_targets_do_not_overlap():
    c = random_walk(400)
    X, y = make_dataset(c)
    h = holdout_len(len(y))
    next_day = {d: c.index[c.index.get_loc(d) + 1] for d in y.index}
    train_target_dates = [next_day[d] for d in y.index[:-h]]
    holdout_target_dates = [next_day[d] for d in y.index[-h:]]
    assert max(train_target_dates) < min(holdout_target_dates)
    result = evaluate_symbol(c)
    assert result.train_end == max(train_target_dates).date()
    assert result.train_end < min(holdout_target_dates).date()
    assert result.holdout_len == h
    assert result.n_train == len(y) - h


def test_choose_method():
    assert choose_method(0.999) == "xgboost"
    assert choose_method(1.0) == "naive"
    assert choose_method(1.2) == "naive"


def test_naive_mae_is_one_step_random_walk():
    c = random_walk(400)
    _, y = make_dataset(c)
    h = holdout_len(len(y))
    errs = [abs(c.iloc[c.index.get_loc(d) + 1] - c.loc[d]) for d in y.index[-h:]]
    result = evaluate_symbol(c)
    assert result.naive_mae == pytest.approx(np.mean(errs))
    assert result.mase == pytest.approx(result.model_mae / result.naive_mae)
    assert result.best_method == choose_method(result.mase)
    assert 0.0 <= result.dir_acc <= 1.0
    assert result.last_date == c.index[-1].date()


def test_insufficient_data_raises():
    c = random_walk(MIN_ROWS - 1 + LOST_ROWS)
    assert len(make_dataset(c)[1]) == MIN_ROWS - 1
    with pytest.raises(InsufficientData):
        evaluate_symbol(c)


def test_exactly_min_rows_evaluates():
    c = random_walk(MIN_ROWS + LOST_ROWS)
    assert len(make_dataset(c)[1]) == MIN_ROWS
    assert isinstance(evaluate_symbol(c), EvalResult)


def test_bad_closes_are_dropped():
    c = random_walk(100)
    c.iloc[5] = np.nan
    c.iloc[6] = 0.0
    c.iloc[7] = -1.0
    cleaned = clean_closes(c.iloc[::-1])  # also unsorted
    assert len(cleaned) == 97
    assert cleaned.index.is_monotonic_increasing
    feats = build_features(cleaned)
    assert not np.isinf(feats.to_numpy(dtype=float)).any()


def test_forecast_naive_repeats_last_close():
    c = random_walk(300)
    out = forecast(c, "naive")
    assert len(out) == 30
    assert all(v == c.iloc[-1] for v in out.values())


def test_forecast_dates_consecutive_even_with_gap():
    c = random_walk(400).drop(pd.Timestamp("2023-06-01"))
    last = c.index[-1].date()
    expected = [last + timedelta(days=k) for k in range(1, 31)]
    assert list(forecast(c, "naive").keys()) == expected
    m = fit_final(c)
    assert list(forecast(c, "xgboost", m).keys()) == expected


def test_forecast_xgboost_can_exceed_training_max():
    t = np.arange(400)
    idx = pd.date_range("2023-01-01", periods=400, freq="D")
    c = pd.Series(100 * np.exp(0.01 * t), index=idx)
    out = forecast(c, "xgboost", fit_final(c))
    assert max(out.values()) > c.max()


def test_forecast_xgboost_requires_model():
    with pytest.raises(ValueError):
        forecast(random_walk(300), "xgboost", None)


def test_model_module_has_no_db_or_http_imports():
    src = open(model.__file__).read()
    assert "psycopg" not in src and "requests" not in src
