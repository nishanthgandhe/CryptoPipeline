"""Admin routes in pipeline/main.py require `Authorization: Bearer <ADMIN_TOKEN>`."""
import pytest
from fastapi.testclient import TestClient

import main

ADMIN_ROUTES = ["/refresh-data", "/refresh-data-sync", "/ingest-only", "/generate-forecasts"]
TOKEN = "test-token-123"


@pytest.fixture
def client(monkeypatch):
    calls = []

    async def fake_run(script_name):
        calls.append(script_name)
        return "ok", "", 0

    # Never start real pipeline subprocesses in tests.
    monkeypatch.setattr(main, "run_python_script", fake_run)
    main.pipeline_status["is_running"] = False
    c = TestClient(main.app)
    c.calls = calls
    return c


@pytest.mark.parametrize("route", ADMIN_ROUTES)
def test_returns_503_when_admin_token_not_configured(client, monkeypatch, route):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    r = client.post(route, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 503
    assert client.calls == []


@pytest.mark.parametrize("route", ADMIN_ROUTES)
def test_returns_401_without_token(client, monkeypatch, route):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = client.post(route)
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"
    assert client.calls == []


@pytest.mark.parametrize("route", ADMIN_ROUTES)
@pytest.mark.parametrize(
    "header",
    ["Bearer wrong-token", f"Basic {TOKEN}", TOKEN, "Bearer ", f"Bearer {TOKEN}x"],
)
def test_returns_401_with_bad_token(client, monkeypatch, route, header):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = client.post(route, headers={"Authorization": header})
    assert r.status_code == 401
    assert client.calls == []


@pytest.mark.parametrize("route", ADMIN_ROUTES)
def test_allows_request_with_correct_token(client, monkeypatch, route):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = client.post(route, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert client.calls, "the pipeline step should have run"


def test_empty_admin_token_counts_as_not_configured(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "")
    r = client.post("/ingest-only", headers={"Authorization": "Bearer "})
    assert r.status_code == 503


@pytest.mark.parametrize("route", ["/", "/health", "/status"])
def test_read_only_routes_stay_public(client, monkeypatch, route):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert client.get(route).status_code == 200


def test_full_pipeline_runs_steps_in_order(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = client.post("/refresh-data-sync", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert client.calls == main.PIPELINE_STEPS
    assert main.PIPELINE_STEPS == ["migrate.py", "ingest.py", "generate_insight.py"]


def test_background_refresh_runs_steps_in_order(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = client.post("/refresh-data", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert client.calls == main.PIPELINE_STEPS


def test_scripts_run_from_pipeline_directory():
    import inspect
    from pathlib import Path

    src = inspect.getsource(main.run_python_script)
    assert '"/app"' not in src
    assert main.PIPELINE_DIR == Path(main.__file__).resolve().parent


def test_forecast_still_runs_when_ingest_fails(monkeypatch):
    calls = []

    async def fake_run(script):
        calls.append(script)
        return "", "boom", (1 if script == "ingest.py" else 0)

    monkeypatch.setattr(main, "run_python_script", fake_run)
    main.pipeline_status["is_running"] = False
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = TestClient(main.app).post("/refresh-data-sync", headers={"Authorization": f"Bearer {TOKEN}"})
    assert calls == main.PIPELINE_STEPS
    assert r.status_code == 500 and "ingest.py" in r.json()["detail"]


def test_failed_migration_stops_the_pipeline(monkeypatch):
    calls = []

    async def fake_run(script):
        calls.append(script)
        return "", "boom", (1 if script == "migrate.py" else 0)

    monkeypatch.setattr(main, "run_python_script", fake_run)
    main.pipeline_status["is_running"] = False
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    r = TestClient(main.app).post("/refresh-data-sync", headers={"Authorization": f"Bearer {TOKEN}"})
    assert calls == ["migrate.py"] and r.status_code == 500
