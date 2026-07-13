import json
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.control_plane.app.db.session import Base
from src.control_plane.app.models.entities import SupersetInstance, Tenant, User
from src.control_plane.app.services import secrets as secret_service


class FakeVaultResponse:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.body


def _vault_settings():
    return SimpleNamespace(
        secret_backend="vault",
        vault_addr="https://vault.example.com",
        vault_token="test-vault-token",
        vault_mount="secret",
        vault_namespace="control-plane",
        vault_timeout_seconds=5,
    )


def test_vault_kv2_reference_round_trip_never_puts_value_in_reference(monkeypatch):
    settings = _vault_settings()
    stored = {}
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        if request.get_method() == "POST":
            stored[request.full_url] = json.loads(request.data.decode("utf-8"))["data"]
            return FakeVaultResponse(b"{}")
        if request.get_method() == "GET":
            return FakeVaultResponse(json.dumps({"data": {"data": stored[request.full_url]}}).encode("utf-8"))
        stored.pop(request.full_url.replace("/metadata/", "/data/"), None)
        return FakeVaultResponse(b"{}")

    monkeypatch.setattr(secret_service, "urlopen", fake_urlopen)
    store = secret_service.VaultKV2SecretStore(settings)
    reference = store.reference_for("superset_instance:42:admin:1")

    store.write(reference, {"username": "admin", "password": "never-in-sql"})

    assert reference.startswith("vault:v2:secret:")
    assert "never-in-sql" not in reference
    assert store.read(reference) == {"username": "admin", "password": "never-in-sql"}
    store.delete(reference)
    assert not stored
    assert all(request.get_header("X-vault-token") == "test-vault-token" for request, _ in requests)


def test_managed_secret_row_contains_only_vault_reference(monkeypatch):
    settings = _vault_settings()
    stored = {}

    def fake_urlopen(request, timeout):
        if request.get_method() == "POST":
            stored[request.full_url] = json.loads(request.data.decode("utf-8"))["data"]
            return FakeVaultResponse(b"{}")
        if request.get_method() == "GET":
            return FakeVaultResponse(json.dumps({"data": {"data": stored[request.full_url]}}).encode("utf-8"))
        stored.pop(request.full_url.replace("/metadata/", "/data/"), None)
        return FakeVaultResponse(b"{}")

    monkeypatch.setattr(secret_service, "get_settings", lambda: settings)
    monkeypatch.setattr(secret_service, "urlopen", fake_urlopen)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    tenant = Tenant(name="Managed", slug="managed")
    actor = User(email="managed@example.local", display_name="Managed")
    session.add_all([tenant, actor])
    session.commit()
    instance = SupersetInstance(tenant_id=tenant.id, url="https://managed.example.com")
    session.add(instance)
    session.commit()

    secret = secret_service.store_superset_admin_secret(
        session,
        instance=instance,
        username="admin",
        password="vault-only-password",
        provider="local",
        actor_user_id=actor.id,
    )
    loaded = secret_service.load_superset_admin_secret(session, secret_id=secret.id, instance=instance)

    assert secret.ciphertext.startswith("vault:v2:secret:")
    assert "vault-only-password" not in secret.ciphertext
    assert loaded.password == "vault-only-password"

    secret_service.delete_secret_reference(secret.ciphertext)
    assert not stored
