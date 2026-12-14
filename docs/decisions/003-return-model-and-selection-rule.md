# 003: Predict next-day returns; serve the model only if it beats naive

Date: 2026-12-13 · Status: accepted

## Context

The 2025 model predicted price levels with min-max scaled features, compared one-step
XGBoost predictions with a fixed-price naive baseline, and served XGBoost when its MAE was
below 1.35–1.40× naive's. A Holt-Winters fallback forecast from a stale point.

## Options considered

1. Keep the price-level model and fix only the threshold.
2. **Return model plus a fair one-step comparison plus a strict rule (chosen).**
3. Direct models for each horizon with walk-forward backtests. Better, but a much bigger
   change; left as a limitation.

## Decision

- **Target:** `log(close[t+1] / close[t])`. Features are scale-free and use closes ≤ t only,
  with no scaler.
- **Naive:** the forecast is `close[t]`. Both models are scored one step ahead on the same
  holdout days (the last 10%, at least 30).
- **Rule:** serve XGBoost only if MASE (its MAE / naive MAE) is below 1.0.
- **Holt-Winters removed.** If XGBoost errors, the job fails instead of switching silently.
- **Fixed hyperparameters,** not tuned against the holdout.
- `pipeline/model.py` is shared by the pipeline and `scripts/evaluate.py`, so the reported
  numbers come from the serving code.

## Tradeoffs

- On 2026-12-14 data, XGBoost lost to naive on all 22 symbols (`reports/eval/latest.md`),
  so naive is served everywhere. That is the intended behaviour, not a failure.
- Days 2–30 are still recursive and unevaluated.
