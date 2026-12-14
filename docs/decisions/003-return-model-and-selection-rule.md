# 003: Predict next-day returns; serve the model only if it significantly beats naive

Date: 2026-12-13 · Updated: 2026-12-14 (DM test, minimum holdout) · Status: accepted

## Context

The 2025 model predicted price levels with min-max scaled features, compared one-step
XGBoost with a fixed-price naive baseline, and served XGBoost at up to 1.35–1.40× naive's
MAE. The first fix (MASE < 1.0 on one holdout) still flipped on noise: TRX had 30 holdout
days, and changing the library versions or platform moved its MASE across 1.0.

## Options considered

1. MASE < 1.0 alone. Simple, but a 1% edge on 30 days is noise.
2. MASE < 1.0 by a margin (e.g. < 0.95). Arbitrary, and ignores how noisy the errors are.
3. **MASE < 1.0 plus a Diebold-Mariano test and a minimum holdout (chosen).**
4. Direct models per horizon with walk-forward backtests. Better, but much bigger; left as a
   limitation.

## Decision

- **Target:** `log(close[t+1] / close[t])`; scale-free features from closes ≤ t, no scaler.
- **Naive:** forecast `close[t]`. Both scored one step ahead on the same holdout days (the
  last 10%, at least 30).
- **DM test:** loss = absolute price error, horizon 1, one-sided (H1: XGBoost's expected loss
  is lower), Harvey-Leybourne-Newbold correction, t distribution with T−1 df. For h = 1 this
  equals a one-sample t-test on the loss differences; a test checks it against scipy's.
- **Rule:** serve XGBoost only if holdout ≥ 60 days, MASE < 1.0 and DM p < 0.05. Otherwise
  serve naive with a reason: "insufficient holdout", "naive as accurate or better" or "not
  significant". NaN falls through to naive.
- Fixed hyperparameters; Holt-Winters removed; `pipeline/model.py` is shared by the pipeline
  and `scripts/evaluate.py`.

## Tradeoffs

- Errors in price terms are heteroskedastic, and ~100 days gives the test little power: a
  real but small edge would be rejected. That bias towards naive is intended.
- On 2026-12-14 data no symbol was significant (`reports/eval/latest.md`). TRX had MASE
  0.987 but p 0.419 on 30 days, so it is served naive; the old rule would have served it.
- Days 2–30 are still recursive and unevaluated.
