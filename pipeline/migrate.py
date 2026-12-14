"""Apply db/migrations/NNN_*.sql in order, once each.

Applied files are recorded in `schema_migrations`. Each file runs in its own transaction
together with its record, so a failing file leaves no trace and is retried next time.
Migrations are additive only; there is no "down".
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

log = logging.getLogger("migrate")

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"


def apply_migrations(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; return the filenames applied now. `conn` must be autocommit."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " filename text PRIMARY KEY,"
        " applied_at timestamptz NOT NULL DEFAULT now())"
    )
    # Keep the bookkeeping table away from Supabase's public API roles.
    conn.execute("ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY")
    conn.execute(
        "DO $$ DECLARE r text; BEGIN "
        "FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP "
        "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN "
        "EXECUTE format('REVOKE ALL ON schema_migrations FROM %I', r); END IF; "
        "END LOOP; END $$"
    )
    done = {row[0] for row in conn.execute("SELECT filename FROM schema_migrations")}
    applied: list[str] = []
    for path in sorted(Path(directory).glob("*.sql")):
        if path.name in done:
            continue
        with conn.transaction():
            conn.execute(path.read_text())
            conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,))
        applied.append(path.name)
        log.info("applied %s", path.name)
    return applied


def connect() -> psycopg.Connection:
    url = os.getenv("DATABASE_URL")
    if url:
        return psycopg.connect(url, autocommit=True)
    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.getenv("DB_NAME", "postgres"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASS"],
        autocommit=True,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv()
    with connect() as conn:
        applied = apply_migrations(conn)
    log.info("%d migration(s) applied", len(applied))


if __name__ == "__main__":
    main()
