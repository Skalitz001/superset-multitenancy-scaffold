from __future__ import annotations

from collections import defaultdict
from threading import Lock


def _label_value(value: str | int) -> str:
    text = str(value).replace("\\", "\\\\").replace("\n", "\\n").replace("\"", "\\\"")
    return f"\"{text}\""


def _labels(labels: dict[str, str | int]) -> str:
    if not labels:
        return ""
    rendered = ",".join(f"{key}={_label_value(value)}" for key, value in sorted(labels.items()))
    return f"{{{rendered}}}"


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = Lock()
        self.http_requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self.http_errors: dict[tuple[str, str, int], int] = defaultdict(int)
        self.http_latency: dict[tuple[str, str, int], tuple[int, float]] = defaultdict(lambda: (0, 0.0))
        self.provisioning_duration: dict[str, tuple[int, float]] = defaultdict(lambda: (0, 0.0))
        self.alerts: dict[tuple[str, str], int] = defaultdict(int)

    def observe_http_request(self, *, method: str, path: str, status_code: int, duration_seconds: float) -> None:
        key = (method.upper(), path, status_code)
        with self._lock:
            self.http_requests[key] += 1
            count, total = self.http_latency[key]
            self.http_latency[key] = (count + 1, total + duration_seconds)
            if status_code >= 500:
                self.http_errors[key] += 1

    def observe_provisioning_duration(self, *, status: str, duration_seconds: float) -> None:
        with self._lock:
            count, total = self.provisioning_duration[status]
            self.provisioning_duration[status] = (count + 1, total + duration_seconds)

    def observe_alert(self, *, name: str, severity: str) -> None:
        with self._lock:
            self.alerts[(name, severity)] += 1

    def render(self, gauges: list[tuple[str, dict[str, str | int], int | float]] | None = None) -> str:
        lines = [
            "# HELP control_plane_http_requests_total Total HTTP requests handled by the control plane.",
            "# TYPE control_plane_http_requests_total counter",
        ]
        with self._lock:
            http_requests = dict(self.http_requests)
            http_errors = dict(self.http_errors)
            http_latency = dict(self.http_latency)
            provisioning_duration = dict(self.provisioning_duration)
            alerts = dict(self.alerts)

        for (method, path, status_code), value in sorted(http_requests.items()):
            labels = _labels({"method": method, "path": path, "status_code": status_code})
            lines.append(f"control_plane_http_requests_total{labels} {value}")
        lines.extend([
            "# HELP control_plane_http_request_errors_total Total 5xx HTTP responses handled by the control plane.",
            "# TYPE control_plane_http_request_errors_total counter",
        ])
        for (method, path, status_code), value in sorted(http_errors.items()):
            labels = _labels({"method": method, "path": path, "status_code": status_code})
            lines.append(f"control_plane_http_request_errors_total{labels} {value}")
        lines.extend([
            "# HELP control_plane_http_request_duration_seconds HTTP request latency summary.",
            "# TYPE control_plane_http_request_duration_seconds summary",
        ])
        for (method, path, status_code), (count, total) in sorted(http_latency.items()):
            labels = _labels({"method": method, "path": path, "status_code": status_code})
            lines.append(f"control_plane_http_request_duration_seconds_count{labels} {count}")
            lines.append(f"control_plane_http_request_duration_seconds_sum{labels} {total:.6f}")
        lines.extend([
            "# HELP control_plane_provisioning_duration_seconds Superset provisioning task duration summary.",
            "# TYPE control_plane_provisioning_duration_seconds summary",
        ])
        for status, (count, total) in sorted(provisioning_duration.items()):
            labels = _labels({"status": status})
            lines.append(f"control_plane_provisioning_duration_seconds_count{labels} {count}")
            lines.append(f"control_plane_provisioning_duration_seconds_sum{labels} {total:.6f}")
        lines.extend([
            "# HELP control_plane_alerts_total Total control-plane alert events emitted.",
            "# TYPE control_plane_alerts_total counter",
        ])
        for (name, severity), value in sorted(alerts.items()):
            labels = _labels({"name": name, "severity": severity})
            lines.append(f"control_plane_alerts_total{labels} {value}")
        if gauges:
            for name, labels, value in gauges:
                lines.append(f"{name}{_labels(labels)} {value}")
        return "\n".join(lines) + "\n"


metrics_registry = MetricsRegistry()
