import importlib.util
import json
import sys
import types
from pathlib import Path
from urllib.error import URLError

import pytest


BRIDGE_PATH = Path("infra/docker/production/control_plane_security.py")


class _Response:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, _limit):
        return self._body


def _load_bridge(monkeypatch):
    superset = types.ModuleType("superset")
    security = types.ModuleType("superset.security")
    security.SupersetSecurityManager = type("SupersetSecurityManager", (), {})
    superset.security = security
    monkeypatch.setitem(sys.modules, "superset", superset)
    monkeypatch.setitem(sys.modules, "superset.security", security)
    module_name = "production_control_plane_security_test"
    spec = importlib.util.spec_from_file_location(module_name, BRIDGE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _production_env(monkeypatch):
    monkeypatch.setenv("SUPERSET_APP_ENV", "production")
    monkeypatch.setenv("CONTROL_PLANE_URL", "https://control.example.com")
    monkeypatch.setenv("CONTROL_PLANE_TENANT_SLUG", "tenant-a")
    monkeypatch.setenv("CONTROL_PLANE_INSTANCE_ID", "42")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_TOKEN", "service-token-value-with-at-least-32-characters")


def _context(instance_id=42):
    return {
        "tenant": {"id": 7, "slug": "tenant-a", "status": "active"},
        "instance": {"id": instance_id, "status": "active"},
        "role_mappings": {
            "Admin": {"tenant_role_name": "TenantAdmin", "base_superset_role": "Alpha"},
        },
        "auth": {"role_claim_keys": ["groups"]},
    }


def test_production_bridge_uses_instance_bound_service_token_and_context(monkeypatch):
    module = _load_bridge(monkeypatch)
    _production_env(monkeypatch)
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return _Response(_context())

    monkeypatch.setattr(module, "urlopen", fake_urlopen)

    payload = module.load_control_plane_security_context(force=True)

    assert payload["instance"]["id"] == 42
    request, timeout = requests[0]
    assert request.full_url == "https://control.example.com/api/v1/superset/security-context/tenant-a"
    assert request.get_header("Authorization") == "Bearer service-token-value-with-at-least-32-characters"
    assert timeout == 3.0
    assert module.role_mapping_from_context() == {
        "Admin": ["TenantAdmin"],
        "TenantAdmin": ["TenantAdmin"],
        "base:Admin": ["Alpha"],
    }


def test_production_bridge_rejects_api_key_fallback(monkeypatch):
    module = _load_bridge(monkeypatch)
    _production_env(monkeypatch)
    monkeypatch.delenv("CONTROL_PLANE_SERVICE_TOKEN")
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "legacy-api-key")

    with pytest.raises(RuntimeError, match="CONTROL_PLANE_SERVICE_TOKEN is required"):
        module.load_control_plane_security_context(force=True)


def test_production_bridge_rejects_instance_mismatch(monkeypatch):
    module = _load_bridge(monkeypatch)
    _production_env(monkeypatch)
    monkeypatch.setattr(module, "urlopen", lambda *_args, **_kwargs: _Response(_context(instance_id=99)))

    with pytest.raises(RuntimeError, match="instance binding is invalid"):
        module.load_control_plane_security_context(force=True)


def test_production_bridge_does_not_serve_stale_context_after_refresh_failure(monkeypatch):
    module = _load_bridge(monkeypatch)
    _production_env(monkeypatch)
    monkeypatch.setenv("CONTROL_PLANE_CONTEXT_CACHE_SECONDS", "1")
    now = [100.0]
    monkeypatch.setattr(module.time, "time", lambda: now[0])
    monkeypatch.setattr(module, "urlopen", lambda *_args, **_kwargs: _Response(_context()))
    assert module.load_control_plane_security_context(force=True)["tenant"]["slug"] == "tenant-a"

    now[0] = 102.0
    monkeypatch.setattr(module, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(URLError("offline")))

    with pytest.raises(RuntimeError, match="security context is unavailable"):
        module.load_control_plane_security_context()
