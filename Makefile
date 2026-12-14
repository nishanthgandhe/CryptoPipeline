.PHONY: test eval migrate

test:
	python -m pytest -q

eval:
	python scripts/evaluate.py

migrate:
	python pipeline/migrate.py
