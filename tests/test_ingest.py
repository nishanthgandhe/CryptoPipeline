"""Tests for pipeline/ingest.py, using recorded API responses (no live HTTP)."""
import json
from pathlib import Path

import pytest

import ingest

FIXTURES = Path(__file__).parent / "fixtures"
BITSTAMP = json.loads((FIXTURES / "bitstamp_ohlc_btcusd.json").read_text())
KRAKEN = json.loads((FIXTURES / "kraken_ohlc_xbtusd.json").read_text())
ROW_KEYS = {"openTime", "closeTime", "open", "high", "low", "close", "volume"}


class FakeResponse:
    def __init__(self, status, payload=None):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ingest.HTTPError(f"HTTP {self.status_code}", response=self)


class FakeSession:
    """Routes by host: bitstamp → bitstamp_status/payload, kraken → kraken payload."""

    def __init__(self, bitstamp_status=200, bitstamp_payload=BITSTAMP, kraken_payload=KRAKEN):
        self.bitstamp = (bitstamp_status, bitstamp_payload)
        self.kraken = kraken_payload
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        if "bitstamp" in url:
            return FakeResponse(*self.bitstamp)
        return FakeResponse(200, self.kraken)


def test_parse_bitstamp_fixture():
    rows = ingest.parse_bitstamp(BITSTAMP)
    assert len(rows) == 3
    first = BITSTAMP["data"]["ohlc"][0]
    assert set(rows[0]) == ROW_KEYS
    assert rows[0]["openTime"] == int(first["timestamp"]) * 1000
    assert rows[0]["closeTime"] == rows[0]["openTime"] + 3600 * 1000
    assert rows[0]["close"] == first["close"] and isinstance(rows[0]["close"], str)


def test_parse_kraken_uses_returned_key():
    assert "XBTUSD" not in KRAKEN["result"] and "XXBTZUSD" in KRAKEN["result"]
    rows = ingest.parse_kraken(KRAKEN)
    assert len(rows) == 2  # the still-open candle (after result["last"]) is dropped
    raw = KRAKEN["result"]["XXBTZUSD"][0]
    assert set(rows[0]) == ROW_KEYS
    assert rows[0]["openTime"] == raw[0] * 1000
    assert rows[0]["close"] == raw[4] and rows[0]["volume"] == raw[6]
    assert [r["openTime"] for r in rows] == sorted(r["openTime"] for r in rows)


def test_kraken_error_payload_raises():
    with pytest.raises(RuntimeError, match="Unknown asset pair"):
        ingest.parse_kraken({"error": ["EQuery:Unknown asset pair"]})


def test_bitstamp_ok_uses_bitstamp():
    source, rows = ingest.fetch_recent("BTC-USD", FakeSession())
    assert source == "Bitstamp" and len(rows) == 3


def test_404_falls_back_to_kraken():
    s = FakeSession(bitstamp_status=404, bitstamp_payload=None)
    source, rows = ingest.fetch_recent("BTC-USD", s)
    assert source == "Kraken" and len(rows) == 2
    assert any("kraken" in u for u in s.urls)


def test_5xx_falls_back_to_kraken():
    source, _ = ingest.fetch_recent("BTC-USD", FakeSession(bitstamp_status=503, bitstamp_payload=None))
    assert source == "Kraken"


def test_main_exits_nonzero_when_a_symbol_fails(monkeypatch):
    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def rollback(self):
            pass

    def fake_fetch(sym, session):
        if sym == "BAD-USD":
            raise RuntimeError("both sources failed")
        return "Bitstamp", ingest.parse_bitstamp(BITSTAMP)

    upserted = []
    monkeypatch.delenv("BACKFILL_DAYS", raising=False)
    monkeypatch.setattr(ingest, "get_conn", lambda: Ctx())
    monkeypatch.setattr(ingest, "get_symbols", lambda: ["BTC-USD", "BAD-USD"])
    monkeypatch.setattr(ingest, "fetch_recent", fake_fetch)
    monkeypatch.setattr(ingest, "upsert_bronze", lambda conn, rows: upserted.append(rows) or len(rows))
    with pytest.raises(SystemExit) as e:
        ingest.main()
    assert e.value.code == 1
    assert len(upserted) == 1 and upserted[0][0][1] == "BTC-USD"


def test_kraken_pair_names():
    assert ingest.kraken_pair("BTC-USD") == "XBTUSD"
    assert ingest.kraken_pair("DOGE-USD") == "XDGUSD"
    assert ingest.kraken_pair("SOL-USD") == "SOLUSD"


def test_backfill_404_skips_without_failing():
    s = FakeSession(bitstamp_status=404, bitstamp_payload=None)
    assert ingest.backfill_bitstamp("XMR-USD", 30, conn=None, session=s) == 0


def test_parse_kraken_drops_open_candle():
    last = KRAKEN["result"]["last"]
    open_ts = KRAKEN["result"]["XXBTZUSD"][-1][0]
    assert open_ts > last  # fixture really contains the in-progress candle
    rows = ingest.parse_kraken(KRAKEN)
    assert all(r["openTime"] // 1000 <= last for r in rows)


def test_empty_bitstamp_page_falls_back_to_kraken():
    s = FakeSession(bitstamp_payload={"data": {"pair": "BTC/USD", "ohlc": []}})
    source, rows = ingest.fetch_recent("BTC-USD", s)
    assert source == "Kraken" and rows


def test_main_rolls_back_after_a_db_error(monkeypatch):
    class Conn:
        rollbacks = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def rollback(self):
            Conn.rollbacks += 1

    calls = []

    def flaky_upsert(conn, rows):
        calls.append(rows[0][1])
        if len(calls) == 1:
            raise RuntimeError("db error")
        return len(rows)

    monkeypatch.delenv("BACKFILL_DAYS", raising=False)
    monkeypatch.setattr(ingest, "get_conn", lambda: Conn())
    monkeypatch.setattr(ingest, "get_symbols", lambda: ["AAA-USD", "BBB-USD"])
    monkeypatch.setattr(ingest, "fetch_recent", lambda sym, s: ("Bitstamp", ingest.parse_bitstamp(BITSTAMP)))
    monkeypatch.setattr(ingest, "upsert_bronze", flaky_upsert)
    with pytest.raises(SystemExit):
        ingest.main()
    assert Conn.rollbacks == 1 and calls == ["AAA-USD", "BBB-USD"]
