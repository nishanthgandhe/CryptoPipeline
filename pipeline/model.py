"""Pure modeling logic: features, target, holdout evaluation and forecasting.

No database or network access here. Both pipeline/generate_insight.py and
scripts/evaluate.py call these functions, so the evaluation report comes from the same
code that produces the served forecasts.

Model: XGBoost predicts the next-day log return, log(close[t+1] / close[t]), from
scale-free features computed only from closes <= t. It is compared with the naive random
walk (tomorrow = today) on the same holdout days, both forecasting one step ahead from the
true close[t]. XGBoost is served only if it has the lower MAE (MASE < 1), a one-sided
Diebold-Mariano test says the difference is significant (p < 0.05), and the holdout has at
least 60 days. Otherwise naive is served, with the reason recorded.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd
import xgboost as xgb
from scipy import stats

MIN_ROWS = 200
HORIZON_DAYS = 30
MIN_SELECTION_HOLDOUT = 60
DM_ALPHA = 0.05

_LAGS = range(1, 15)
_STAT_WINDOWS = (7, 14, 30)
_SMA_WINDOWS = (5, 10, 20)

FEATURE_COLUMNS: list[str] = (
    [f"ret_lag_{k}" for k in _LAGS]
    + [f"ret_mean_{w}" for w in _STAT_WINDOWS]
    + [f"ret_std_{w}" for w in _STAT_WINDOWS]
    + [f"close_sma_{w}" for w in _SMA_WINDOWS]
    + ["range_pos_5"]
)

# Closes needed to compute every feature for the last row (30-day return stats need 31).
_FEATURE_TAIL = 31


class InsufficientData(Exception):
    """Too few usable rows to evaluate a symbol."""


@dataclass(frozen=True, kw_only=True)
class EvalResult:
    model_mae: float
    naive_mae: float
    mase: float
    dm_stat: float
    dm_pvalue: float
    dir_acc: float
    best_method: str
    reason: str
    n_train: int
    holdout_len: int
    train_end: date
    last_date: date


def clean_closes(close: pd.Series) -> pd.Series:
    """Float closes on a sorted DatetimeIndex, without NaN or non-positive values."""
    s = pd.to_numeric(close, errors="coerce").astype(float)
    s.index = pd.DatetimeIndex(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s[s > 0].dropna()


def build_features(close: pd.Series) -> pd.DataFrame:
    """Features at each row use only that row's close and earlier ones."""
    r = np.log(close).diff()
    cols: dict[str, pd.Series] = {}
    for k in _LAGS:
        cols[f"ret_lag_{k}"] = r.shift(k - 1)
    for w in _STAT_WINDOWS:
        cols[f"ret_mean_{w}"] = r.rolling(w).mean()
    for w in _STAT_WINDOWS:
        cols[f"ret_std_{w}"] = r.rolling(w).std()
    for w in _SMA_WINDOWS:
        cols[f"close_sma_{w}"] = close / close.rolling(w).mean()
    lo, hi = close.rolling(5).min(), close.rolling(5).max()
    span = hi - lo
    cols["range_pos_5"] = ((close - lo) / span.where(span > 0)).where(span > 0, 0.5).where(hi.notna())
    return pd.DataFrame(cols, index=close.index)[FEATURE_COLUMNS]


def build_target(close: pd.Series) -> pd.Series:
    """Next-day log return; NaN on the last row (its next close is unknown)."""
    return np.log(close.shift(-1) / close)


def make_dataset(close: pd.Series) -> tuple[pd.DataFrame, pd.Series]:
    X = build_features(close)
    y = build_target(close)
    mask = X.notna().all(axis=1) & y.notna()
    return X[mask], y[mask]


def holdout_len(n: int) -> int:
    return max(30, n // 10)


def dm_test(loss_model, loss_naive) -> tuple[float, float]:
    """One-sided Diebold-Mariano test for one-step forecasts.

    H0: both forecasts have equal expected loss. H1: the model's expected loss is lower.
    d_t = loss_model_t - loss_naive_t. For horizon 1 the long-run variance of d is just its
    variance (no autocovariance terms). The Harvey-Leybourne-Newbold correction scales the
    statistic by sqrt((T - 1) / T) and compares it with a t distribution with T - 1 degrees
    of freedom; for h = 1 that equals a one-sample t-test of mean(d) < 0.

    Returns (statistic, p-value); negative statistics favour the model.
    """
    lm = np.asarray(loss_model, dtype=float)
    ln = np.asarray(loss_naive, dtype=float)
    if lm.shape != ln.shape or lm.ndim != 1 or len(lm) < 2:
        raise ValueError("need two equal-length 1-D loss series with at least 2 points")
    d = lm - ln
    n = len(d)
    mean = float(d.mean())
    var = float(d.var())  # population variance, as in Diebold-Mariano (1995)
    if var == 0.0:  # every day differs by the same amount: the sign decides
        if mean == 0.0:
            return 0.0, 1.0
        return (-np.inf, 0.0) if mean < 0 else (np.inf, 1.0)
    stat = mean / np.sqrt(var / n) * np.sqrt((n - 1) / n)
    return float(stat), float(stats.t.cdf(stat, df=n - 1))


def choose_method(mase: float, dm_pvalue: float, holdout: int) -> tuple[str, str]:
    """Serve XGBoost only if it is more accurate, significantly so, on enough days.

    Comparisons are written as `not x < y` so NaN falls through to naive.
    """
    if holdout < MIN_SELECTION_HOLDOUT:
        return "naive", "insufficient holdout"
    if not mase < 1.0:
        return "naive", "naive as accurate or better"
    if not dm_pvalue < DM_ALPHA:
        return "naive", "not significant"
    return "xgboost", "significantly beats naive"


def make_model() -> xgb.XGBRegressor:
    return xgb.XGBRegressor(
        n_estimators=200,
        max_depth=3,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        random_state=42,
        n_jobs=1,
    )


def _dataset_or_raise(close: pd.Series) -> tuple[pd.Series, pd.DataFrame, pd.Series]:
    close = clean_closes(close)
    X, y = make_dataset(close)
    if len(y) < MIN_ROWS:
        raise InsufficientData(f"{len(y)} usable rows, need {MIN_ROWS}")
    return close, X, y


def evaluate_symbol(close: pd.Series) -> EvalResult:
    close, X, y = _dataset_or_raise(close)
    h = holdout_len(len(y))
    model = make_model().fit(X.iloc[:-h], y.iloc[:-h])
    pred = model.predict(X.iloc[-h:])

    pos = close.index.get_indexer(X.index[-h:])
    today = close.iloc[pos].to_numpy()
    actual = close.iloc[pos + 1].to_numpy()

    model_err = np.abs(today * np.exp(pred) - actual)
    naive_err = np.abs(today - actual)
    model_mae = float(np.mean(model_err))
    naive_mae = float(np.mean(naive_err))
    if naive_mae > 0:
        mase = model_mae / naive_mae
    else:  # flat holdout: naive is perfect, so the model can only tie or lose
        mase = 1.0 if model_mae == 0 else float("inf")

    dm_stat, dm_pvalue = dm_test(model_err, naive_err)
    best_method, reason = choose_method(mase, dm_pvalue, h)

    last_train_pos = close.index.get_loc(X.index[-h - 1])
    return EvalResult(
        model_mae=model_mae,
        naive_mae=naive_mae,
        mase=float(mase),
        dm_stat=dm_stat,
        dm_pvalue=dm_pvalue,
        dir_acc=float(np.mean(np.sign(pred) == np.sign(y.iloc[-h:].to_numpy()))),
        best_method=best_method,
        reason=reason,
        n_train=len(y) - h,
        holdout_len=h,
        train_end=close.index[last_train_pos + 1].date(),
        last_date=close.index[-1].date(),
    )


def fit_final(close: pd.Series) -> xgb.XGBRegressor:
    """Refit on every row with a known target, so forecasts start from the latest close."""
    _, X, y = _dataset_or_raise(close)
    return make_model().fit(X, y)


def forecast(
    close: pd.Series, method: str, model: xgb.XGBRegressor | None = None, horizon: int = HORIZON_DAYS
) -> dict[date, float]:
    """Forecast closes for the `horizon` calendar days after the last close.

    Day 1 is the evaluated one-step forecast. Days 2..horizon are recursive: each
    predicted close is appended and the features are recomputed from the extended series.
    """
    close = clean_closes(close)
    last_day = close.index[-1]
    days = [last_day + pd.Timedelta(days=k) for k in range(1, horizon + 1)]

    if method == "naive":
        last = float(close.iloc[-1])
        return {d.date(): last for d in days}
    if method != "xgboost":
        raise ValueError(f"unknown method: {method}")
    if model is None:
        raise ValueError("xgboost forecast needs a fitted model")

    ext = close.iloc[-_FEATURE_TAIL:].copy()
    out: dict[date, float] = {}
    for d in days:
        feats = build_features(ext).iloc[[-1]]
        r = float(model.predict(feats)[0])
        nxt = float(ext.iloc[-1] * np.exp(r))
        ext = pd.concat([ext.iloc[1:], pd.Series([nxt], index=[d])])
        out[d.date()] = nxt
    return out
