import asyncio
import json
import logging

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.control_plane.app.main import http_exception_handler
from src.control_plane.app.core.logging import JsonFormatter
from src.control_plane.app.db.session import Base
from src.control_plane.app.services.audit import record_audit_event
from src.control_plane.app.security.redaction import redact_payload, redact_sensitive_text


def test_redact_sensitive_text_covers_uri_bearer_and_key_value_forms():
    value = (
        "postgresql://db-user:db-password@db.example/reporting "
        "Authorization: Bearer access-token password=plain-password"
    )

    redacted = redact_sensitive_text(value)

    assert "db-password" not in redacted
    assert "access-token" not in redacted
    assert "plain-password" not in redacted
    assert "***:***@db.example" in redacted
    assert "Bearer [REDACTED]" in redacted


def test_redact_payload_preserves_identifiers_but_removes_secret_values():
    payload = {
        "secret_id": 42,
        "purpose": "sync_user",
        "credentials": {"username": "admin", "password": "plain-password"},
        "items": [{"access_token": "access-token"}],
    }

    redacted = redact_payload(payload)

    assert redacted == {
        "secret_id": 42,
        "purpose": "sync_user",
        "credentials": {"username": "admin", "password": "[REDACTED]"},
        "items": [{"access_token": "[REDACTED]"}],
    }


def test_http_exception_handler_redacts_detail():
    response = asyncio.run(
        http_exception_handler(
            None,
            HTTPException(status_code=502, detail={"password": "plain-password", "instance_id": 7}),
        )
    )

    assert response.status_code == 502
    assert json.loads(response.body) == {"detail": {"password": "[REDACTED]", "instance_id": 7}}


def test_audit_event_persists_redacted_payload():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()

    event = record_audit_event(
        db,
        action="test.redaction",
        target_type="test",
        target_id=1,
        payload={"password": "plain-password", "secret_id": 99},
    )

    assert json.loads(event.payload_json) == {"password": "[REDACTED]", "secret_id": 99}


def test_structured_logger_redacts_message_and_fields():
    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="request failed password=plain-password",
        args=(),
        exc_info=None,
    )
    record.access_token = "access-token"

    rendered = JsonFormatter().format(record)

    assert "plain-password" not in rendered
    assert "access-token" not in rendered
