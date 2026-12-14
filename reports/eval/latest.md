# 1-day forecast evaluation

Generated 2026-12-14 by `scripts/evaluate.py` from Bitstamp daily candles (`reports/eval/2026-12-14/prices.csv`, up to 1095 days per symbol).

Environment: Python 3.13.5, xgboost 3.4.1, numpy 2.5.5, pandas 3.1.2, scikit-learn 1.10.0, scipy 1.18.1 (Darwin arm64), installed from `pipeline/requirements.lock`. Re-running from the snapshot reproduces this report only with these versions; other xgboost or Python versions can change the numbers.

For each symbol, XGBoost predicts the next-day log return from features of past closes only. It is scored against the naive forecast (tomorrow's close = today's close) on the same holdout days (the last 10% of rows, at least 30), both forecasting one day ahead from the true previous close. MASE = XGBoost MAE / naive MAE; below 1.0 means XGBoost was more accurate on these days. DM p is the one-sided Diebold-Mariano p-value (absolute price error, horizon 1, Harvey-Leybourne-Newbold correction) for "XGBoost has lower expected error than naive".

The pipeline serves XGBoost only if MASE < 1.0, DM p < 0.05 and the holdout has at least 60 days. Otherwise it serves naive, with the reason below.

**No symbol significantly beat naive**: none of the 22 evaluated symbols had a Diebold-Mariano p-value below 0.05. MASE was below 1.0 for 0 of them, and XGBoost is served for 0. Median MASE: 1.051.

| Symbol | XGBoost MAE | Naive MAE | MASE | DM p | Direction correct | Served | Reason | Holdout days | Train end |
|---|---:|---:|---:|---:|---:|---|---|---:|---|
| BTC-USD | 1,283.47 | 1,221.45 | 1.051 | 0.921 | 52.8% | naive | naive as accurate or better | 106 | 2026-08-29 |
| ETH-USD | 49.52 | 41.67 | 1.188 | 0.998 | 44.3% | naive | naive as accurate or better | 106 | 2026-08-29 |
| XRP-USD | 0.02911 | 0.02798 | 1.040 | 0.795 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| LTC-USD | 1.46 | 1.35 | 1.082 | 0.961 | 51.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| BCH-USD | 7.86 | 7.35 | 1.070 | 0.938 | 55.7% | naive | naive as accurate or better | 106 | 2026-08-29 |
| LINK-USD | 0.3356 | 0.3245 | 1.034 | 0.845 | 46.2% | naive | naive as accurate or better | 106 | 2026-08-29 |
| ADA-USD | 0.005546 | 0.005437 | 1.020 | 0.680 | 57.5% | naive | naive as accurate or better | 106 | 2026-08-29 |
| XLM-USD | 0.004777 | 0.004751 | 1.006 | 0.548 | 56.6% | naive | naive as accurate or better | 106 | 2026-08-29 |
| SOL-USD | 2.23 | 2.13 | 1.048 | 0.913 | 51.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| DOT-USD | 0.03454 | 0.03213 | 1.075 | 0.956 | 50.0% | naive | naive as accurate or better | 106 | 2026-08-29 |
| DOGE-USD | 0.002026 | 0.001875 | 1.081 | 0.983 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| AVAX-USD | 0.2943 | 0.2554 | 1.152 | 0.999 | 50.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| TRX-USD | 0.003992 | 0.003946 | 1.012 | 0.572 | 53.3% | naive | insufficient holdout | 30 | 2026-11-13 |
| ALGO-USD | 0.004004 | 0.003766 | 1.063 | 0.971 | 52.8% | naive | naive as accurate or better | 106 | 2026-08-29 |
| ICP-USD | 0.09893 | 0.09314 | 1.062 | 0.942 | 50.6% | naive | naive as accurate or better | 87 | 2026-09-17 |
| NEAR-USD | 0.2053 | 0.1908 | 1.076 | 0.956 | 49.1% | naive | naive as accurate or better | 106 | 2026-08-29 |
| HBAR-USD | 0.002436 | 0.00238 | 1.023 | 0.722 | 62.3% | naive | naive as accurate or better | 106 | 2026-08-29 |
| UNI-USD | 0.2957 | 0.2815 | 1.051 | 0.912 | 53.8% | naive | naive as accurate or better | 106 | 2026-08-29 |
| AAVE-USD | 4.40 | 4.21 | 1.045 | 0.944 | 48.1% | naive | naive as accurate or better | 106 | 2026-08-29 |
| INJ-USD | 0.2876 | 0.2807 | 1.025 | 0.755 | 51.9% | naive | naive as accurate or better | 106 | 2026-08-29 |
| GRT-USD | 0.0008066 | 0.0007818 | 1.032 | 0.732 | 58.5% | naive | naive as accurate or better | 106 | 2026-08-29 |
| POL-USD | 0.002466 | 0.002121 | 1.163 | 0.971 | 44.4% | naive | insufficient holdout | 45 | 2026-10-29 |

Only the 1-day forecast is evaluated. Days 2–30 are produced recursively and are not evaluated. This is a single holdout split, with no prediction intervals.
