import base64
import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import UTC, datetime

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
    secret = Secret(
        tenant_id=instance.tenant_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        key_version=_next_secret_version(db, target_type=target_type, target_id=target_id, name=name),
        ciphertext=encrypt_secret_value(f"{username}\n{provider}\n{password}"),
        created_by=actor_user_id,
        rotated_at=datetime.now(UTC),
    )
    db.add(secret)
    db.commit()
    db.refresh(secret)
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
        username, provider, password = decrypt_secret_value(secret.ciphertext).split("\n", 2)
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
    secret = Secret(
        tenant_id=instance.tenant_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        key_version=_next_secret_version(db, target_type=target_type, target_id=target_id, name=name),
        ciphertext=encrypt_secret_value(f"{username}\n{provider}\n{password}\n{instance.url}"),
        created_by=actor_user_id,
        rotated_at=datetime.now(UTC),
    )
    db.add(secret)
    db.commit()
    db.refresh(secret)
    return secret
