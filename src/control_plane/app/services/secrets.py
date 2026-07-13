import base64
import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from sqlalchemy.orm import Session

from src.control_plane.app.core.alerting import emit_alert
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.models.entities import Secret, SupersetInstance
from src.control_plane.app.services.audit import record_audit_event


@dataclass(frozen=True)
class SupersetAdminSecret:
    username: str
    password: str
    provider: str


class VaultKV2SecretStore:
    """Small Vault KV v2 adapter that keeps secret values out of SQL rows."""

    def __init__(self, settings: Any):
        self.base_url = settings.vault_addr.rstrip("/")
        self.token = settings.vault_token
        self.mount = settings.vault_mount
        self.namespace = settings.vault_namespace
        self.timeout = settings.vault_timeout_seconds

    def reference_for(self, identity: str) -> str:
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        return f"vault:v2:{self.mount}:{digest}"

    def _reference_digest(self, reference: str) -> str:
        prefix, version, mount, digest = reference.split(":", 3)
        if prefix != "vault" or version != "v2" or mount != self.mount or len(digest) != 64:
            raise ValueError("Invalid managed secret reference")
        try:
            int(digest, 16)
        except ValueError as exc:
            raise ValueError("Invalid managed secret reference") from exc
        return digest

    def _request(self, method: str, endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/v1/{quote(self.mount, safe='')}/{endpoint}"
        headers = {
            "Accept": "application/json",
            "X-Vault-Token": self.token,
        }
        if self.namespace:
            headers["X-Vault-Namespace"] = self.namespace
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read()
        except HTTPError as exc:
            if method == "DELETE" and exc.code == 404:
                return {}
            raise RuntimeError(f"Vault secret backend request failed with HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError("Vault secret backend request failed") from exc
        if not body:
            return {}
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Vault secret backend returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise RuntimeError("Vault secret backend returned an invalid response")
        return decoded

    def write(self, reference: str, values: dict[str, str]) -> None:
        digest = self._reference_digest(reference)
        self._request("POST", f"data/control-plane-{digest}", {"data": values})

    def read(self, reference: str) -> dict[str, str]:
        digest = self._reference_digest(reference)
        response = self._request("GET", f"data/control-plane-{digest}")
        try:
            values = response["data"]["data"]
        except (KeyError, TypeError) as exc:
            raise RuntimeError("Vault secret backend returned no secret data") from exc
        if not isinstance(values, dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in values.items()):
            raise RuntimeError("Vault secret backend returned invalid secret data")
        return values

    def delete(self, reference: str) -> None:
        digest = self._reference_digest(reference)
        self._request("DELETE", f"metadata/control-plane-{digest}")


def _key_stream(key: bytes, nonce: bytes, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    while sum(len(block) for block in blocks) < length:
        blocks.append(hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_secret_value(value: str) -> str:
    """Encrypt a local development secret using a keyed stream.

    This keeps plaintext out of the control-plane database for the MVP. Production
    should replace this with KMS/Vault/Fernet and managed key rotation.
    """
    key = hashlib.sha256(get_settings().secret_encryption_key.encode("utf-8")).digest()
    nonce = os.urandom(16)
    plaintext = value.encode("utf-8")
    stream = _key_stream(key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(key, nonce + ciphertext, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")


def decrypt_secret_value(token: str) -> str:
    key = hashlib.sha256(get_settings().secret_encryption_key.encode("utf-8")).digest()
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    nonce, tag, ciphertext = raw[:16], raw[16:48], raw[48:]
    expected = hmac.new(key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Secret integrity check failed")
    stream = _key_stream(key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    return plaintext.decode("utf-8")


def _configured_secret_store() -> VaultKV2SecretStore | None:
    backend = get_settings().secret_backend.strip().lower()
    if backend == "local":
        return None
    if backend == "vault":
        return VaultKV2SecretStore(get_settings())
    raise RuntimeError("Unsupported secret backend")


def _store_secret_payload(*, identity: str, local_value: str, values: dict[str, str]) -> str:
    store = _configured_secret_store()
    if store is None:
        return encrypt_secret_value(local_value)
    reference = store.reference_for(identity)
    store.write(reference, values)
    return reference


def delete_secret_reference(reference: str) -> None:
    if not reference.startswith("vault:v2:"):
        if get_settings().secret_backend.strip().lower() == "vault":
            raise ValueError("Legacy local secret cannot be deleted with the Vault backend")
        return
    store = _configured_secret_store()
    if store is None:
        raise ValueError("Managed secret requires the Vault backend")
    store.delete(reference)


def _load_secret_payload(secret: Secret) -> dict[str, str]:
    if secret.ciphertext.startswith("vault:v2:"):
        store = _configured_secret_store()
        if store is None:
            raise ValueError("Managed secret requires the Vault backend")
        return store.read(secret.ciphertext)
    if get_settings().secret_backend.strip().lower() != "local":
        raise ValueError("Legacy local secret is not allowed with the managed backend")
    username, provider, password = decrypt_secret_value(secret.ciphertext).split("\n", 2)
    return {"username": username, "provider": provider, "password": password}


def _next_secret_version(db: Session, *, target_type: str, target_id: str, name: str) -> int:
    latest = (
        db.query(Secret.key_version)
        .filter(
            Secret.target_type == target_type,
            Secret.target_id == target_id,
            Secret.name == name,
        )
        .order_by(Secret.key_version.desc())
        .first()
    )
    return 1 if latest is None else latest[0] + 1


def store_superset_admin_secret(
    db: Session,
    *,
    instance: SupersetInstance,
    username: str,
    password: str,
    provider: str,
    actor_user_id: int,
) -> Secret:
    target_type = "superset_instance"
    target_id = str(instance.id)
    name = "superset_admin_credentials"
    key_version = _next_secret_version(db, target_type=target_type, target_id=target_id, name=name)
    secret_value = f"{username}\n{provider}\n{password}"
    storage_ref = _store_secret_payload(
        identity=f"{target_type}:{target_id}:{name}:{key_version}",
        local_value=secret_value,
        values={"username": username, "provider": provider, "password": password},
    )
    secret = Secret(
        tenant_id=instance.tenant_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        key_version=key_version,
        ciphertext=storage_ref,
        created_by=actor_user_id,
        rotated_at=datetime.now(UTC),
    )
    try:
        db.add(secret)
        db.commit()
        db.refresh(secret)
    except Exception:
        db.rollback()
        delete_secret_reference(storage_ref)
        raise
    return secret


def load_superset_admin_secret(
    db: Session,
    *,
    secret_id: int,
    instance: SupersetInstance,
    actor_user_id: int | None = None,
    purpose: str | None = None,
) -> SupersetAdminSecret:
    secret = db.get(Secret, secret_id)
    if not secret:
        emit_alert(
            "secret_access_anomaly",
            severity="critical",
            summary="Superset admin secret lookup referenced a missing secret.",
            secret_id=secret_id,
            instance_id=instance.id,
            tenant_id=instance.tenant_id,
            reason="missing_secret",
        )
        raise ValueError("Secret not found")
    if secret.target_type != "superset_instance" or secret.target_id != str(instance.id):
        emit_alert(
            "secret_access_anomaly",
            severity="critical",
            summary="Superset admin secret lookup attempted to use a secret outside the instance scope.",
            secret_id=secret_id,
            instance_id=instance.id,
            tenant_id=instance.tenant_id,
            secret_target_type=secret.target_type,
            secret_target_id=secret.target_id,
            reason="scope_mismatch",
        )
        raise ValueError("Secret is not scoped to this Superset instance")
    try:
        values = _load_secret_payload(secret)
        username = values["username"]
        provider = values["provider"]
        password = values["password"]
    except Exception:
        emit_alert(
            "secret_access_anomaly",
            severity="critical",
            summary="Superset admin secret could not be decrypted.",
            secret_id=secret_id,
            instance_id=instance.id,
            tenant_id=instance.tenant_id,
            reason="decrypt_failed",
        )
        raise
    if actor_user_id is not None and purpose:
        record_audit_event(
            db,
            action="secret.accessed",
            target_type="secret",
            target_id=secret.id,
            actor_user_id=actor_user_id,
            tenant_id=instance.tenant_id,
            payload={"instance_id": instance.id, "purpose": purpose},
        )
    return SupersetAdminSecret(username=username, provider=provider, password=password)

def store_superset_user_secret(
    db: Session,
    *,
    instance: SupersetInstance,
    user_id: int,
    username: str,
    password: str,
    provider: str,
    actor_user_id: int,
) -> Secret:
    target_type = "superset_instance_user"
    target_id = f"{instance.id}:{user_id}:{username}"
    name = "superset_user_credentials"
    key_version = _next_secret_version(db, target_type=target_type, target_id=target_id, name=name)
    secret_value = f"{username}\n{provider}\n{password}\n{instance.url}"
    storage_ref = _store_secret_payload(
        identity=f"{target_type}:{target_id}:{name}:{key_version}",
        local_value=secret_value,
        values={"username": username, "provider": provider, "password": password, "base_url": instance.url},
    )
    secret = Secret(
        tenant_id=instance.tenant_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        key_version=key_version,
        ciphertext=storage_ref,
        created_by=actor_user_id,
        rotated_at=datetime.now(UTC),
    )
    try:
        db.add(secret)
        db.commit()
        db.refresh(secret)
    except Exception:
        db.rollback()
        delete_secret_reference(storage_ref)
        raise
    return secret
