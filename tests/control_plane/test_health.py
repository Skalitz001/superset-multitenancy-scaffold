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
    client = TestClient(app)
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readyz_returns_503_when_database_unavailable(monkeypatch):
    from src.control_plane.app import main

    monkeypatch.setattr(main, "engine", _FailingEngine())
    client = TestClient(app)
    response = client.get("/readyz")
    assert response.status_code == 503
