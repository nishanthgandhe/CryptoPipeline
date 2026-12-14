"""Migrations apply cleanly, are idempotent, and keep the public anon role read-only.

Needs a Postgres superuser connection in DATABASE_URL; skipped otherwise. Each test runs
in its own throwaway database.
"""
import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

import migrate

DATABASE_URL = os.getenv("DATABASE_URL")
MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL not set")


@pytest.fixture
def conn():
    name = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = psycopg.conninfo.make_conninfo(DATABASE_URL, dbname=name)
    c = psycopg.connect(url, autocommit=True)
    try:
        yield c
    finally:
        c.close()
        with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_apply_twice_is_noop(conn):
    assert migrate.apply_migrations(conn, MIGRATIONS) == ["001_tables.sql", "002_views.sql"]
    assert migrate.apply_migrations(conn, MIGRATIONS) == []


def test_anon_cannot_insert(conn):
    migrate.apply_migrations(conn, MIGRATIONS)
    conn.execute("SET ROLE anon")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(
            "INSERT INTO public.bronze_ticks (source, symbol, ts, payload) "
            "VALUES ('x', 'BTC-USD', now(), '{}'::jsonb)"
        )


@pytest.mark.parametrize(
    "view",
    ["symbols", "price_daily", "price_last_120d", "latest_spot",
     "latest_forecasts_all", "latest_forecast_insight"],
)
def test_anon_can_select_views(conn, view):
    migrate.apply_migrations(conn, MIGRATIONS)
    conn.execute("SET ROLE anon")
    conn.execute(sql.SQL("SELECT * FROM public.{}").format(sql.Identifier(view))).fetchall()


def test_pipeline_rows_flow_through_views(conn):
    migrate.apply_migrations(conn, MIGRATIONS)
    for hour, close in ((22, "100"), (23, "101.5")):
        conn.execute(
            "INSERT INTO public.bronze_ticks (source, symbol, ts, payload) VALUES "
            "('crypto', 'BTC-USD', %s, jsonb_build_object('close', %s::text, 'open', '1', "
            "'high', '1', 'low', '1', 'volume', '1'))",
            (f"2026-12-12 {hour}:00+00", close),
        )
    rows = conn.execute("SELECT ds::text, close FROM public.price_daily").fetchall()
    assert [(d, float(c)) for d, c in rows] == [("2026-12-12", 101.5)]


def test_failed_migration_not_recorded(conn, tmp_path):
    (tmp_path / "001_ok.sql").write_text("CREATE TABLE t_ok (x int);")
    (tmp_path / "002_bad.sql").write_text("CREATE TABLE t_bad (x int); SELECT 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate.apply_migrations(conn, tmp_path)
    applied = [r[0] for r in conn.execute("SELECT filename FROM schema_migrations").fetchall()]
    assert applied == ["001_ok.sql"]
    assert conn.execute("SELECT to_regclass('t_bad')").fetchone()[0] is None
    assert conn.execute("SELECT to_regclass('t_ok')").fetchone()[0] == "t_ok"


def test_generate_insight_writes_match_schema(conn):
    """Contract check: generate_insight's reads and writes match the migrated schema."""
    from datetime import date

    from psycopg.rows import dict_row

    import generate_insight as gi
    from model import EvalResult

    migrate.apply_migrations(conn, MIGRATIONS)
    for day, close in (("2026-12-11", "100"), ("2026-12-12", "101.5")):
        conn.execute(
            "INSERT INTO public.bronze_ticks (source, symbol, ts, payload) VALUES "
            "('crypto', 'BTC-USD', %s, jsonb_build_object('close', %s::text))",
            (f"{day} 23:00+00", close),
        )
    conn.row_factory = dict_row
    closes = gi.load_closes(conn, "BTC-USD")
    assert list(closes) == [100.0, 101.5]

    res = EvalResult(1.0, 2.0, 0.5, 0.6, "xgboost", 100, 30, date(2026, 12, 1), date(2026, 12, 12))
    gi.write_results(conn, "BTC-USD", res, {date(2026, 12, 13): 102.0, date(2026, 12, 14): 103.0})
    row = conn.execute("SELECT * FROM public.latest_forecast_insight").fetchone()
    assert row["forecast_for_day"] == date(2026, 12, 13) and row["forecast_close"] == 102.0
    assert row["details"].startswith("1-day holdout (30 days)")
    assert len(conn.execute("SELECT * FROM public.latest_forecasts_all").fetchall()) == 2
