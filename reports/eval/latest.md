# 1-day forecast evaluation

Generated 2026-12-14 by `scripts/evaluate.py` from Bitstamp daily candles (`reports/eval/2026-12-14/prices.csv`, up to 1095 days per symbol).

Environment: Python 3.13.18, xgboost 3.4.1, numpy 2.5.5, pandas 3.1.2, scikit-learn 1.10.0, scipy 1.18.1 (Linux x86_64), installed from `pipeline/requirements.lock`. Re-running from the snapshot reproduces this report only in this environment, platform included: other library versions, or the same versions on another platform, change the numbers.

For each symbol, XGBoost predicts the next-day log return from features of past closes only. It is scored against the naive forecast (tomorrow's close = today's close) on the same holdout days (the last 10% of rows, at least 30), both forecasting one day ahead from the true previous close. MASE = XGBoost MAE / naive MAE; below 1.0 means XGBoost was more accurate on these days. DM p is the one-sided Diebold-Mariano p-value (absolute price error, horizon 1, Harvey-Leybourne-Newbold correction) for "XGBoost has lower expected error than naive".

The pipeline serves XGBoost only if MASE < 1.0, DM p < 0.05 and the holdout has at least 60 days. Otherwise it serves naive, with the reason below.

**No symbol significantly beat naive**: none of the 22 evaluated symbols had a Diebold-Mariano p-value below 0.05. MASE was below 1.0 for 1 of them, and XGBoost is served for 0. Median MASE: 1.054.

| Symbol | XGBoost MAE | Naive MAE | MASE | DM p | Direction correct | Served | Reason | Holdout days | Train end |
|---|---:|---:|---:|---:|---:|---|---|---:|---|
| BTC-USD | 1,311.40 | 1,221.45 | 1.074 | 0.961 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| ETH-USD | 49.85 | 41.67 | 1.196 | 0.999 | 41.5% | naive | naive as accurate or better | 106 | 2026-08-29 |
| XRP-USD | 0.02923 | 0.02798 | 1.045 | 0.821 | 49.1% | naive | naive as accurate or better | 106 | 2026-08-29 |
| LTC-USD | 1.48 | 1.35 | 1.099 | 0.978 | 48.1% | naive | naive as accurate or better | 106 | 2026-08-29 |
| BCH-USD | 7.95 | 7.35 | 1.083 | 0.977 | 56.6% | naive | naive as accurate or better | 106 | 2026-08-29 |
| LINK-USD | 0.3321 | 0.3245 | 1.024 | 0.770 | 47.2% | naive | naive as accurate or better | 106 | 2026-08-29 |
| ADA-USD | 0.005656 | 0.005437 | 1.040 | 0.845 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| XLM-USD | 0.004871 | 0.004751 | 1.025 | 0.705 | 51.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| SOL-USD | 2.25 | 2.13 | 1.056 | 0.935 | 48.1% | naive | naive as accurate or better | 106 | 2026-08-29 |
| DOT-USD | 0.03384 | 0.03213 | 1.053 | 0.894 | 51.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| DOGE-USD | 0.001968 | 0.001875 | 1.050 | 0.914 | 54.7% | naive | naive as accurate or better | 106 | 2026-08-29 |
| AVAX-USD | 0.2878 | 0.2554 | 1.127 | 0.995 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| TRX-USD | 0.003894 | 0.003946 | 0.987 | 0.419 | 60.0% | naive | insufficient holdout | 30 | 2026-11-13 |
| ALGO-USD | 0.004006 | 0.003766 | 1.064 | 0.967 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| ICP-USD | 0.09815 | 0.09314 | 1.054 | 0.922 | 52.9% | naive | naive as accurate or better | 87 | 2026-09-17 |
| NEAR-USD | 0.2017 | 0.1908 | 1.057 | 0.878 | 54.7% | naive | naive as accurate or better | 106 | 2026-08-29 |
| HBAR-USD | 0.002459 | 0.00238 | 1.033 | 0.791 | 66.0% | naive | naive as accurate or better | 106 | 2026-08-29 |
| UNI-USD | 0.3021 | 0.2815 | 1.073 | 0.962 | 52.8% | naive | naive as accurate or better | 106 | 2026-08-29 |
| AAVE-USD | 4.32 | 4.21 | 1.024 | 0.793 | 51.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| INJ-USD | 0.2896 | 0.2807 | 1.032 | 0.806 | 55.7% | naive | naive as accurate or better | 106 | 2026-08-29 |
| GRT-USD | 0.0008049 | 0.0007818 | 1.030 | 0.702 | 57.5% | naive | naive as accurate or better | 106 | 2026-08-29 |
| POL-USD | 0.002348 | 0.002121 | 1.107 | 0.897 | 42.2% | naive | insufficient holdout | 45 | 2026-10-29 |

Only the 1-day forecast is evaluated. Days 2–30 are produced recursively and are not evaluated. This is a single holdout split, with no prediction intervals.
