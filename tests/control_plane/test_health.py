from fastapi.testclient import TestClient

from src.control_plane.app.main import app


def test_health():
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


class _ReadyConnection:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, statement):
        return None


class _ReadyEngine:
    def connect(self):
        return _ReadyConnection()


class _FailingEngine:
    def connect(self):
        raise RuntimeError("database unavailable")


def test_healthz():
    client = TestClient(app)
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_checks_database(monkeypatch):
    from src.control_plane.app import main

    monkeypatch.setattr(main, "engine", _ReadyEngine())
    monkeypatch.setattr(main, "database_schema_revision_state", lambda _connection: (("head",), ("head",)))
    client = TestClient(app)
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readyz_returns_503_when_database_schema_is_behind(monkeypatch):
    from src.control_plane.app import main

    monkeypatch.setattr(main, "engine", _ReadyEngine())
    monkeypatch.setattr(main, "database_schema_revision_state", lambda _connection: ((), ("head",)))
    client = TestClient(app)

    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"detail": "database schema is not at the expected migration head"}


def test_readyz_returns_503_when_database_unavailable(monkeypatch):
    from src.control_plane.app import main

    monkeypatch.setattr(main, "engine", _FailingEngine())
    client = TestClient(app)
    response = client.get("/readyz")
    assert response.status_code == 503


def test_request_id_header_is_echoed():
    client = TestClient(app)
    response = client.get("/healthz", headers={"X-Request-ID": "req-test-123"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-test-123"


def test_request_id_header_is_generated_when_missing():
    client = TestClient(app)
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.headers["X-Request-ID"]


def test_metrics_endpoint_exposes_request_and_database_gauges(monkeypatch):
    from src.control_plane.app import main

    monkeypatch.setattr(
        main,
        "_metrics_gauges",
        lambda: [("control_plane_tenants_total", {"status": "active"}, 2)],
    )
    client = TestClient(app)
    client.get("/healthz")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "control_plane_http_requests_total" in response.text
    assert "path=\"/healthz\"" in response.text
    assert "control_plane_tenants_total{status=\"active\"} 2" in response.text


def test_traceparent_header_is_preserved_with_new_span():
    client = TestClient(app)
    trace_id = "1234567890abcdef1234567890abcdef"
    response = client.get(
        "/healthz",
        headers={"traceparent": f"00-{trace_id}-1111111111111111-01"},
    )

    assert response.status_code == 200
    assert response.headers["traceparent"].startswith(f"00-{trace_id}-")
    assert response.headers["traceparent"].endswith("-01")
