from __future__ import annotations

import logging
from collections import defaultdict
from threading import Lock
from typing import Any

from src.control_plane.app.core.metrics import metrics_registry
from src.control_plane.app.core.request_context import get_source_ip, request_context_payload

log = logging.getLogger("control_plane.alerts")

_auth_failure_lock = Lock()
_auth_failures: dict[tuple[str, str], int] = defaultdict(int)
AUTH_FAILURE_ALERT_THRESHOLD = 3


def emit_alert(name: str, *, severity: str = "warning", summary: str, **labels: Any) -> None:
    clean_labels = {key: value for key, value in labels.items() if value is not None}
    metrics_registry.observe_alert(name=name, severity=severity)
    log.warning(
        "control_plane_alert",
        extra={
            "alert": name,
            "severity": severity,
            "summary": summary,
            **request_context_payload(),
            **clean_labels,
        },
    )


def record_auth_failure(reason: str) -> int:
    source_ip = get_source_ip() or "unknown"
    key = (source_ip, reason)
    with _auth_failure_lock:
        _auth_failures[key] += 1
        count = _auth_failures[key]
    if count >= AUTH_FAILURE_ALERT_THRESHOLD:
        emit_alert(
            "repeated_auth_failures",
            severity="critical",
            summary="Repeated control-plane authentication failures detected.",
            source_ip=source_ip,
            reason=reason,
            failure_count=count,
        )
    return count
