"""Ingest hourly OHLC candles into bronze_ticks.

Recent candles come from Bitstamp. If Bitstamp fails (404 for an unlisted pair, a 5xx,
or a network error) the symbol falls back to Kraken. With BACKFILL_DAYS > 0, Bitstamp is
paged further back first. A failing symbol does not stop the others, but the script
exits 1 at the end so the scheduled job shows as failed.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

import psycopg
import requests
from dotenv import load_dotenv
from requests import HTTPError

from symbols import get_symbols

log = logging.getLogger("ingest")

HEADERS = {"User-Agent": "cryptopipe/0.2"}
STEP_SEC = 3600
BITSTAMP_MAX = 1000
RECENT_LIMIT = 300
RETRYABLE = (429, 500, 502, 503, 504)


def get_conn() -> psycopg.Connection:
    url = os.getenv("DATABASE_URL")
    if url:
        return psycopg.connect(url)
    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.getenv("DB_NAME", "postgres"),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASS"],
    )


def bitstamp_pair(symbol_std: str) -> str:
    return symbol_std.replace("-", "").lower()


def kraken_pair(symbol_std: str) -> str:
    base, quote = symbol_std.split("-")
    base = {"BTC": "XBT", "DOGE": "XDG"}.get(base.upper(), base.upper())
    return f"{base}{quote.upper()}"


def _row(open_ts: int, o, h, low, c, v) -> dict:
    return {
        "openTime": open_ts * 1000,
        "closeTime": (open_ts + STEP_SEC) * 1000,
        "open": str(o),
        "high": str(h),
        "low": str(low),
        "close": str(c),
        "volume": str(v),
    }


def parse_bitstamp(payload: dict) -> list[dict]:
    ohlc = ((payload or {}).get("data") or {}).get("ohlc") or []
    rows = [_row(int(c["timestamp"]), c["open"], c["high"], c["low"], c["close"], c.get("volume", "0")) for c in ohlc]
    return sorted(rows, key=lambda r: r["openTime"])


def parse_kraken(payload: dict) -> list[dict]:
    """Kraken keys the result by its own pair name (XBTUSD comes back as XXBTZUSD).

    The last entry is the still-open candle (its time is after result["last"]); drop it so
    a partial close is never stored.
    """
    if payload.get("error"):
        raise RuntimeError(f"Kraken error: {payload['error']}")
    keys = [k for k in payload.get("result", {}) if k != "last"]
    if len(keys) != 1:
        raise RuntimeError(f"unexpected Kraken result keys: {keys}")
    last = payload["result"].get("last")
    rows = [
        _row(int(k[0]), k[1], k[2], k[3], k[4], k[6])
        for k in payload["result"][keys[0]]
        if last is None or int(k[0]) <= int(last)
    ]
    return sorted(rows, key=lambda r: r["openTime"])


def fetch_bitstamp(symbol: str, session, end_ts: int, limit: int) -> list[dict]:
    r = session.get(
        f"https://www.bitstamp.net/api/v2/ohlc/{bitstamp_pair(symbol)}/",
        params={"step": STEP_SEC, "limit": limit, "end": end_ts, "exclude_current_candle": "true"},
        headers=HEADERS,
        timeout=20,
    )
    r.raise_for_status()
    return parse_bitstamp(r.json())


def fetch_kraken(symbol: str, session) -> list[dict]:
    r = session.get(
        "https://api.kraken.com/0/public/OHLC",
        params={"pair": kraken_pair(symbol), "interval": 60},
        headers=HEADERS,
        timeout=30,
    )
    r.raise_for_status()
    return parse_kraken(r.json())[-RECENT_LIMIT:]


def fetch_recent(symbol: str, session) -> tuple[str, list[dict]]:
    """Latest candles from Bitstamp, or from Kraken if Bitstamp fails or returns nothing."""
    try:
        rows = fetch_bitstamp(symbol, session, int(time.time()), RECENT_LIMIT)
        if rows:
            return "Bitstamp", rows
        log.warning("[%s] Bitstamp returned no candles; falling back to Kraken", symbol)
    except (HTTPError, requests.RequestException) as e:
        log.warning("[%s] Bitstamp failed (%s); falling back to Kraken", symbol, e)
    return "Kraken", fetch_kraken(symbol, session)


def normalize_to_bronze_rows(symbol: str, rows: list[dict]) -> list[tuple]:
    return [
        ("crypto", symbol, datetime.fromtimestamp(p["openTime"] / 1000, tz=timezone.utc), json.dumps(p))
        for p in rows
    ]


def upsert_bronze(conn, rows: list[tuple]) -> int:
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO public.bronze_ticks (source, symbol, ts, payload)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (symbol, ts) DO UPDATE
              SET source = EXCLUDED.source, payload = EXCLUDED.payload, ingested_at = now()
            """,
            rows,
        )
    conn.commit()
    return len(rows)


def backfill_bitstamp(symbol: str, days: int, conn, session) -> int:
    """Page Bitstamp back `days` days. Skips on 404, retries transient errors, raises others."""
    earliest = int(time.time()) - days * 86400
    end, total, retries = int(time.time()), 0, 0
    while True:
        try:
            page = fetch_bitstamp(symbol, session, end, BITSTAMP_MAX)
        except HTTPError as e:
            status = getattr(e.response, "status_code", None)
            if status == 404:
                log.warning("[%s] not listed on Bitstamp; skipping backfill", symbol)
                return total
            if status in RETRYABLE and retries < 5:
                retries += 1
                time.sleep(1.5 * retries)
                continue
            raise
        retries = 0
        if not page:
            break
        total += upsert_bronze(conn, normalize_to_bronze_rows(symbol, page))
        oldest = page[0]["openTime"] // 1000
        if oldest <= earliest:
            break
        end = oldest - 1
        time.sleep(0.25)
    return total


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv()
    symbols = get_symbols()
    backfill_days = int(os.getenv("BACKFILL_DAYS", "0") or 0)
    session = requests.Session()
    failed: list[str] = []
    with get_conn() as conn:
        for sym in symbols:
            try:
                if backfill_days > 0:
                    n = backfill_bitstamp(sym, backfill_days, conn, session)
                    log.info("[%s] backfilled %d rows", sym, n)
                source, rows = fetch_recent(sym, session)
                n = upsert_bronze(conn, normalize_to_bronze_rows(sym, rows))
                log.info("[%s] %s: %d candles upserted", sym, source, n)
            except Exception:
                log.exception("[%s] failed", sym)
                failed.append(sym)
                conn.rollback()  # don't let one DB error abort every later symbol
    if failed:
        log.error("failed symbols: %s", ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
