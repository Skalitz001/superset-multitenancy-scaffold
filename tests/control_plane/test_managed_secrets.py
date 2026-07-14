import json
import pytest
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.control_plane.app.db.session import Base
from src.control_plane.app.models.entities import SupersetInstance, Secret, Tenant, User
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

def test_local_secret_ciphertext_survives_configured_key_rotation(monkeypatch):
    old_settings = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="old-development-key",
        secret_encryption_key_version=1,
        secret_encryption_previous_keys="",
    )
    new_settings = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="new-development-key",
        secret_encryption_key_version=2,
        secret_encryption_previous_keys="1:old-development-key",
    )

    monkeypatch.setattr(secret_service, "get_settings", lambda: old_settings)
    old_token = secret_service.encrypt_secret_value("rotatable-secret")
    assert old_token.startswith("v1:")

    monkeypatch.setattr(secret_service, "get_settings", lambda: new_settings)
    assert secret_service.decrypt_secret_value(old_token) == "rotatable-secret"
    new_token = secret_service.encrypt_secret_value("rotatable-secret")
    assert new_token.startswith("v2:")
    assert secret_service.decrypt_secret_value(new_token) == "rotatable-secret"

    missing_previous_key = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="new-development-key",
        secret_encryption_key_version=2,
        secret_encryption_previous_keys="",
    )
    monkeypatch.setattr(secret_service, "get_settings", lambda: missing_previous_key)
    with pytest.raises(ValueError, match="key version"):
        secret_service.decrypt_secret_value(old_token)


def test_bulk_reencrypt_local_secrets_rotates_ciphertext_to_current_key(monkeypatch):
    old_settings = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="old-development-key",
        secret_encryption_key_version=1,
        secret_encryption_previous_keys="",
    )
    new_settings = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="new-development-key",
        secret_encryption_key_version=2,
        secret_encryption_previous_keys="1:old-development-key",
    )
    monkeypatch.setattr(secret_service, "get_settings", lambda: old_settings)
    old_token = secret_service.encrypt_secret_value("bulk-rotation-secret")

    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    tenant = Tenant(name="Rotate", slug="rotate")
    actor = User(email="rotate@example.local", display_name="Rotate")
    session.add_all([tenant, actor])
    session.commit()
    instance = SupersetInstance(tenant_id=tenant.id, url="https://rotate.example.com")
    session.add(instance)
    session.commit()
    secret = Secret(
        tenant_id=tenant.id,
        target_type="superset_instance",
        target_id=str(instance.id),
        name="superset_admin_credentials",
        ciphertext=old_token,
        key_version=1,
        created_by=actor.id,
    )
    session.add(secret)
    session.commit()

    try:
        monkeypatch.setattr(secret_service, "get_settings", lambda: new_settings)
        assert secret_service.bulk_reencrypt_local_secrets(session) == 1
        session.refresh(secret)
        assert secret.ciphertext.startswith("v2:")
        assert secret_service.decrypt_secret_value(secret.ciphertext) == "bulk-rotation-secret"
        assert "bulk-rotation-secret" not in secret.ciphertext
    finally:
        session.close()


def test_bulk_reencrypt_local_secrets_fails_closed_for_vault(monkeypatch):
    monkeypatch.setattr(secret_service, "get_settings", _vault_settings)
    with pytest.raises(ValueError, match="SECRET_BACKEND=local"):
        secret_service.bulk_reencrypt_local_secrets(None)


def test_pending_provisioning_secret_round_trip_is_encrypted_and_scoped(monkeypatch):
    settings = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="pending-development-key",
        secret_encryption_key_version=1,
        secret_encryption_previous_keys="",
    )
    monkeypatch.setattr(secret_service, "get_settings", lambda: settings)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    tenant = Tenant(name="Pending", slug="pending")
    actor = User(email="pending@example.local", display_name="Pending")
    session.add_all([tenant, actor])
    session.commit()

    secret = secret_service.store_provisioning_admin_secret(
        session,
        job_id=77,
        tenant_id=tenant.id,
        username="admin",
        password="pending-admin-password",
        provider="db",
        actor_user_id=actor.id,
    )
    assert "pending-admin-password" not in secret.ciphertext
    loaded = secret_service.load_provisioning_admin_secret(session, secret_id=secret.id, job_id=77)
    assert loaded.password == "pending-admin-password"
    with pytest.raises(ValueError, match="scoped"):
        secret_service.load_provisioning_admin_secret(session, secret_id=secret.id, job_id=78)

    secret_service.delete_provisioning_admin_secret(session, secret_id=secret.id, job_id=77)
    assert session.query(Secret).filter(Secret.target_type == "provisioning_job").count() == 0
    session.close()
