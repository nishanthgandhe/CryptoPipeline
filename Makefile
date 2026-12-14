.PHONY: test eval reproduce migrate lock

SNAPSHOT ?= reports/eval/2026-12-14/prices.csv

test:
	python -m pytest -q

eval:
	python scripts/evaluate.py

# Re-run the evaluation offline from the committed snapshot. Needs the pinned environment.
reproduce:
	python scripts/evaluate.py --from-csv $(SNAPSHOT)

migrate:
	python pipeline/migrate.py

# Re-pin every dependency for Python 3.13 on all platforms (needs uv).
lock:
	uv pip compile --universal --python-version 3.13 pipeline/requirements.txt pipeline/requirements-dev.txt -o pipeline/requirements.lock --custom-compile-command "make lock"
