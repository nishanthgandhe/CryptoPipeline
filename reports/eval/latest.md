# 1-day forecast evaluation

Generated 2026-12-14 by `scripts/evaluate.py` from Bitstamp daily candles (`reports/eval/2026-12-14/prices.csv`, up to 1095 days per symbol).

For each symbol, XGBoost predicts the next-day log return from features of past closes only. It is scored against the naive forecast (tomorrow's close = today's close) on the same holdout days (the last 10% of rows, at least 30), both forecasting one day ahead from the true previous close. MASE = XGBoost MAE / naive MAE; below 1.0 means XGBoost was more accurate. The pipeline serves XGBoost only when MASE < 1.0.

**XGBoost beat naive on 0 of 22 evaluated symbols.** Median MASE: 1.052.

| Symbol | XGBoost MAE | Naive MAE | MASE | Direction correct | Served | Holdout days | Train end |
|---|---:|---:|---:|---:|---|---:|---|
| BTC-USD | 1,294.44 | 1,221.45 | 1.060 | 48.1% | naive | 106 | 2026-08-29 |
| ETH-USD | 50.06 | 41.67 | 1.202 | 36.8% | naive | 106 | 2026-08-29 |
| XRP-USD | 0.02927 | 0.02798 | 1.046 | 52.8% | naive | 106 | 2026-08-29 |
| LTC-USD | 1.40 | 1.35 | 1.038 | 51.9% | naive | 106 | 2026-08-29 |
| BCH-USD | 7.90 | 7.35 | 1.075 | 60.4% | naive | 106 | 2026-08-29 |
| LINK-USD | 0.3283 | 0.3245 | 1.012 | 50.9% | naive | 106 | 2026-08-29 |
| ADA-USD | 0.005552 | 0.005437 | 1.021 | 56.6% | naive | 106 | 2026-08-29 |
| XLM-USD | 0.004911 | 0.004751 | 1.034 | 52.8% | naive | 106 | 2026-08-29 |
| SOL-USD | 2.24 | 2.13 | 1.054 | 50.9% | naive | 106 | 2026-08-29 |
| DOT-USD | 0.03403 | 0.03213 | 1.059 | 47.2% | naive | 106 | 2026-08-29 |
| DOGE-USD | 0.002096 | 0.001875 | 1.118 | 50.0% | naive | 106 | 2026-08-29 |
| AVAX-USD | 0.2967 | 0.2554 | 1.162 | 47.2% | naive | 106 | 2026-08-29 |
| TRX-USD | 0.003979 | 0.003946 | 1.008 | 56.7% | naive | 30 | 2026-11-13 |
| ALGO-USD | 0.004049 | 0.003766 | 1.075 | 50.0% | naive | 106 | 2026-08-29 |
| ICP-USD | 0.09781 | 0.09314 | 1.050 | 48.3% | naive | 87 | 2026-09-17 |
| NEAR-USD | 0.2089 | 0.1908 | 1.095 | 52.8% | naive | 106 | 2026-08-29 |
| HBAR-USD | 0.002444 | 0.00238 | 1.027 | 57.5% | naive | 106 | 2026-08-29 |
| UNI-USD | 0.2975 | 0.2815 | 1.057 | 56.6% | naive | 106 | 2026-08-29 |
| AAVE-USD | 4.30 | 4.21 | 1.020 | 50.9% | naive | 106 | 2026-08-29 |
| INJ-USD | 0.2851 | 0.2807 | 1.016 | 56.6% | naive | 106 | 2026-08-29 |
| GRT-USD | 0.0008049 | 0.0007818 | 1.030 | 53.8% | naive | 106 | 2026-08-29 |
| POL-USD | 0.002355 | 0.002121 | 1.110 | 44.4% | naive | 45 | 2026-10-29 |

Only the 1-day forecast is evaluated. Days 2–30 are produced recursively and are not evaluated. This is a single holdout split, with no prediction intervals.
