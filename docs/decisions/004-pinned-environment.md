# 004: Pin every dependency with a uv lockfile

Date: 2026-12-14 · Status: accepted

## Context

`requirements.txt` had only lower bounds. Re-running the evaluation from the same snapshot
with a newer xgboost changed every MASE, and once flipped a symbol across 1.0. A committed
report is only meaningful if the environment that produced it can be rebuilt.

## Options considered

1. pip-compile (pip-tools). Resolves for the current platform only, so a lock made on macOS
   misses Linux-only dependencies such as xgboost's `nvidia-nccl`.
2. **`uv pip compile --universal` into `pipeline/requirements.lock` (chosen).** One file with
   platform markers, installed with plain `pip install -r`.
3. `uv lock` with a `pyproject.toml`. Better long-term, but means packaging the repo.

## Decision

- `pipeline/requirements.txt` and `requirements-dev.txt` keep the loose constraints;
  `make lock` compiles both into `pipeline/requirements.lock` for **Python 3.13**.
- CI and the scheduled job install only from the lock, on Python 3.13.
- `reports/eval/latest.md` records Python, xgboost, numpy, pandas, scikit-learn, scipy and the
  platform. The reference platform is the CI runner (ubuntu-latest, x86_64, Python 3.13.18):
  the committed report is generated there, and CI fails if regenerating it changes a byte.

## Tradeoffs

- Targeting 3.13 only: a universal lock from 3.11 forked versions by Python (xgboost 3.2.0
  on 3.11, 3.4.1 on 3.12+), which would defeat the pin.
- Dev tools (pytest, httpx) are in the same lock as runtime deps: one file, slightly larger
  installs.
- The lock is not enough on its own: the same versions on macOS arm64 give different
  numbers (floating-point results differ between platforms). Local runs on a Mac can't reproduce
  the report; CI can.
- No hashes: exact versions, but not supply-chain verified.
