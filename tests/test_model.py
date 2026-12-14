"""Tests for pipeline/model.py: features, target, split, evaluation, forecasting."""
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest
from scipy import stats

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
    dm_test,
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


def test_choose_method_requires_significance_and_enough_holdout():
    # (MASE, DM p-value, holdout days) -> (served, reason)
    assert choose_method(0.90, 0.01, 60) == ("xgboost", "significantly beats naive")
    assert choose_method(0.90, 0.01, 59) == ("naive", "insufficient holdout")
    assert choose_method(0.90, 0.05, 100) == ("naive", "not significant")
    assert choose_method(0.99, 0.30, 100) == ("naive", "not significant")
    assert choose_method(1.00, 0.50, 100) == ("naive", "naive as accurate or better")
    assert choose_method(1.20, 0.99, 100) == ("naive", "naive as accurate or better")
    # MASE < 1 alone is no longer enough (TRX in the 2026-12-14 report: 30 holdout days).
    assert choose_method(0.987, 0.40, 30)[0] == "naive"


def test_choose_method_handles_nan_and_inf():
    assert choose_method(float("nan"), float("nan"), 100)[0] == "naive"
    assert choose_method(float("inf"), 1.0, 100)[0] == "naive"


def test_dm_test_matches_one_sample_t_test():
    # With h = 1 and the Harvey-Leybourne-Newbold correction, DM equals a one-sample
    # t-test on the loss differentials; check against scipy's independent implementation.
    rng = np.random.default_rng(3)
    loss_model = np.abs(rng.normal(0, 1.0, 80))
    loss_naive = np.abs(rng.normal(0, 1.1, 80))
    stat, p = dm_test(loss_model, loss_naive)
    ref = stats.ttest_1samp(loss_model - loss_naive, 0.0, alternative="less")
    assert stat == pytest.approx(ref.statistic)
    assert p == pytest.approx(ref.pvalue)


def test_dm_test_hand_computed():
    # d = [-1, -2, -3, -2]: mean -2, population variance 0.5, T = 4.
    # DM = -2 / sqrt(0.5 / 4); HLN factor sqrt((T - 1) / T); t with 3 df.
    stat, p = dm_test([1, 1, 1, 1], [2, 3, 4, 3])
    expected = -2 / np.sqrt(0.5 / 4) * np.sqrt(3 / 4)
    assert stat == pytest.approx(expected)
    assert p == pytest.approx(stats.t.cdf(expected, df=3))


def test_dm_test_direction_and_symmetry():
    rng = np.random.default_rng(4)
    a = np.abs(rng.normal(0, 1.0, 200))
    b = a + np.abs(rng.normal(0.5, 0.1, 200))  # b is clearly worse
    _, p_better = dm_test(a, b)
    _, p_worse = dm_test(b, a)
    assert p_better < 0.001
    assert p_worse > 0.999
    assert p_better + p_worse == pytest.approx(1.0)


def test_dm_test_degenerate_cases():
    assert dm_test([1, 2, 3], [1, 2, 3]) == (0.0, 1.0)  # identical losses
    stat, p = dm_test([1, 1, 1], [2, 2, 2])  # constant improvement, zero variance
    assert stat == -np.inf and p == 0.0
    stat, p = dm_test([2, 2, 2], [1, 1, 1])
    assert stat == np.inf and p == 1.0
    with pytest.raises(ValueError):
        dm_test([1.0], [2.0])
    with pytest.raises(ValueError):
        dm_test([1.0, 2.0], [1.0])


def test_naive_mae_is_one_step_random_walk():
    c = random_walk(400)
    _, y = make_dataset(c)
    h = holdout_len(len(y))
    errs = [abs(c.iloc[c.index.get_loc(d) + 1] - c.loc[d]) for d in y.index[-h:]]
    result = evaluate_symbol(c)
    assert result.naive_mae == pytest.approx(np.mean(errs))
    assert result.mase == pytest.approx(result.model_mae / result.naive_mae)
    assert (result.best_method, result.reason) == choose_method(
        result.mase, result.dm_pvalue, result.holdout_len
    )
    assert 0.0 <= result.dir_acc <= 1.0
    assert result.last_date == c.index[-1].date()


def test_dm_pvalue_uses_holdout_absolute_price_errors():
    c = random_walk(400)
    X, y = make_dataset(c)
    h = holdout_len(len(y))
    pred = model.make_model().fit(X.iloc[:-h], y.iloc[:-h]).predict(X.iloc[-h:])
    today = np.array([c.loc[d] for d in y.index[-h:]])
    actual = np.array([c.iloc[c.index.get_loc(d) + 1] for d in y.index[-h:]])
    stat, p = dm_test(np.abs(today * np.exp(pred) - actual), np.abs(today - actual))
    result = evaluate_symbol(c)
    assert result.dm_stat == pytest.approx(stat)
    assert result.dm_pvalue == pytest.approx(p)
    assert 0.0 <= result.dm_pvalue <= 1.0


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
