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


def supabase_like_defaults(conn):
    """Mimic Supabase: anon/authenticated get ALL on new tables and views in public."""
    conn.execute(
        "DO $$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='anon') THEN CREATE ROLE anon NOLOGIN; END IF; "
        "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF; "
        "END $$"
    )
    conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated")


def test_anon_cannot_write_through_views_with_supabase_defaults(conn):
    supabase_like_defaults(conn)
    migrate.apply_migrations(conn, MIGRATIONS)
    conn.execute(
        "INSERT INTO public.bronze_ticks (source, symbol, ts, payload) "
        "VALUES ('crypto', 'BTC-USD', now(), '{\"close\": \"1\"}'::jsonb)"
    )
    conn.execute("SET ROLE anon")
    for stmt in ("UPDATE public.silver_prices SET symbol = 'HACKED'",
                 "DELETE FROM public.silver_prices",
                 "INSERT INTO public.bronze_ticks (source, symbol, ts, payload) VALUES ('x','y',now(),'{}')"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(stmt)
    conn.execute("SELECT * FROM public.silver_prices").fetchall()  # reads still allowed
    conn.execute("RESET ROLE")
    assert conn.execute("SELECT count(*) FROM public.bronze_ticks").fetchone()[0] == 1


def test_anon_cannot_touch_schema_migrations_with_supabase_defaults(conn):
    supabase_like_defaults(conn)
    migrate.apply_migrations(conn, MIGRATIONS)
    conn.execute("SET ROLE anon")
    for stmt in ("SELECT * FROM schema_migrations",
                 "DELETE FROM schema_migrations",
                 "INSERT INTO schema_migrations (filename) VALUES ('999_skip.sql')"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(stmt)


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

    res = EvalResult(
        model_mae=1.0, naive_mae=2.0, mase=0.5, dm_stat=-3.0, dm_pvalue=0.002, dir_acc=0.6,
        best_method="xgboost", reason="significantly beats naive", n_train=100, holdout_len=60,
        train_end=date(2026, 12, 1), last_date=date(2026, 12, 12),
    )
    gi.write_results(conn, "BTC-USD", res, {date(2026, 12, 13): 102.0, date(2026, 12, 14): 103.0})
    row = conn.execute("SELECT * FROM public.latest_forecast_insight").fetchone()
    assert row["forecast_for_day"] == date(2026, 12, 13) and row["forecast_close"] == 102.0
    assert row["details"].startswith("1-day holdout (60 days)")
    assert row["details"].endswith("DM p = 0.002. Serving xgboost: significantly beats naive.")
    assert len(conn.execute("SELECT * FROM public.latest_forecasts_all").fetchall()) == 2


def test_upsert_bronze_replaces_a_partial_candle(conn):
    import ingest

    migrate.apply_migrations(conn, MIGRATIONS)
    partial = ingest._row(1797210000, 1, 1, 1, "100", 1)
    final = ingest._row(1797210000, 1, 1, 1, "105", 1)
    ingest.upsert_bronze(conn, ingest.normalize_to_bronze_rows("BTC-USD", [partial]))
    ingest.upsert_bronze(conn, ingest.normalize_to_bronze_rows("BTC-USD", [final]))
    rows = conn.execute("SELECT payload->>'close' FROM public.bronze_ticks").fetchall()
    assert rows == [("105",)]


def test_load_closes_excludes_the_unfinished_utc_day(conn):
    from psycopg.rows import dict_row

    import generate_insight as gi

    migrate.apply_migrations(conn, MIGRATIONS)
    conn.execute(
        "INSERT INTO public.bronze_ticks (source, symbol, ts, payload) VALUES "
        "('crypto', 'BTC-USD', date_trunc('day', now()) - interval '1 hour', '{\"close\": \"100\"}'), "
        "('crypto', 'BTC-USD', now(), '{\"close\": \"999\"}')"
    )
    conn.row_factory = dict_row
    assert list(gi.load_closes(conn, "BTC-USD")) == [100.0]
