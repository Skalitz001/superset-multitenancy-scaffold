import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from src.control_plane.app.core.request_context import get_request_id, get_trace_id, outbound_context_headers
from src.control_plane.app.security.outbound_url import SupersetURLPolicyError, validate_superset_base_url

log = logging.getLogger("control_plane.superset_client")


def _trace_extra(*, base_url: str, method: str, path: str, status_code: int | None, duration_seconds: float) -> dict[str, Any]:
    return {
        "base_url": base_url,
        "method": method.upper(),
        "path": path,
        "status_code": status_code,
        "duration_seconds": round(duration_seconds, 6),
        "correlation_id": get_request_id(),
        "trace_id": get_trace_id(),
    }


@dataclass(frozen=True)
class SupersetCredentials:
    base_url: str
    username: str
    password: str
    provider: str = "db"


class SupersetClientError(RuntimeError):
    pass


class SupersetClient:
    """Small Apache Superset REST client for post-provision bootstrap tasks.

    This is intentionally minimal. It supports health checks and login token
    acquisition first; role/user/database automation will build on this class.
    """

    def __init__(self, base_url: str, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._cookies: httpx.Cookies | None = None

    def _url(self, path: str) -> str:
        try:
            base_url = validate_superset_base_url(self.base_url, resolve_dns=True)
        except SupersetURLPolicyError as exc:
            raise SupersetClientError(str(exc)) from exc
        return f"{base_url}{path}"

    def health(self) -> dict[str, Any]:
        path = "/health"
        url = self._url(path)
        started_at = time.perf_counter()
        try:
            response = httpx.get(url, headers=outbound_context_headers(), timeout=self.timeout, follow_redirects=False)
            log.info("superset_http_call", extra=_trace_extra(base_url=self.base_url, method="get", path=path, status_code=response.status_code, duration_seconds=time.perf_counter() - started_at))
            response.raise_for_status()
            try:
                return response.json()
            except ValueError:
                return {"status": response.text or "ok"}
        except httpx.HTTPError as exc:
            log.warning("superset_health_failed", extra={"base_url": self.base_url, "error": str(exc)})
            raise SupersetClientError(str(exc)) from exc

    def login(self, credentials: SupersetCredentials) -> str:
        path = "/api/v1/security/login"
        url = self._url(path)
        payload = {
            "username": credentials.username,
            "password": credentials.password,
            "provider": credentials.provider,
            "refresh": True,
        }
        started_at = time.perf_counter()
        try:
            response = httpx.post(url, headers=outbound_context_headers(), json=payload, timeout=self.timeout, follow_redirects=False)
            log.info("superset_http_call", extra=_trace_extra(base_url=self.base_url, method="post", path=path, status_code=response.status_code, duration_seconds=time.perf_counter() - started_at))
            response.raise_for_status()
            token = response.json().get("access_token")
            if not token:
                raise SupersetClientError("Superset login response did not include access_token")
            return token
        except httpx.HTTPError as exc:
            log.warning("superset_login_failed", extra={"base_url": self.base_url, "error": str(exc)})
            raise SupersetClientError(str(exc)) from exc

    def csrf_token(self, access_token: str) -> str:
        path = "/api/v1/security/csrf_token/"
        url = self._url(path)
        headers = {"Authorization": f"Bearer {access_token}", **outbound_context_headers()}
        started_at = time.perf_counter()
        try:
            response = httpx.get(url, headers=headers, timeout=self.timeout, follow_redirects=False)
            log.info("superset_http_call", extra=_trace_extra(base_url=self.base_url, method="get", path=path, status_code=response.status_code, duration_seconds=time.perf_counter() - started_at))
            response.raise_for_status()
            self._cookies = response.cookies
            token = response.json().get("result")
            if not token:
                raise SupersetClientError("Superset CSRF response did not include result")
            return token
        except httpx.HTTPError as exc:
            log.warning("superset_csrf_failed", extra={"base_url": self.base_url, "error": str(exc)})
            raise SupersetClientError(str(exc)) from exc

    def get_current_user(self, access_token: str) -> dict[str, Any]:
        return self.authenticated_get(access_token, "/api/v1/me/")

    def list_roles(self, access_token: str) -> dict[str, Any]:
        return self.authenticated_get(access_token, "/api/v1/security/roles/")

    def list_users(self, access_token: str) -> dict[str, Any]:
        return self.authenticated_get(access_token, "/api/v1/security/users/")

    def list_databases(self, access_token: str) -> dict[str, Any]:
        return self.authenticated_get(access_token, "/api/v1/database/")

    def list_datasets(self, access_token: str) -> dict[str, Any]:
        return self.authenticated_get(access_token, "/api/v1/dataset/")

    def list_charts(self, access_token: str) -> dict[str, Any]:
        return self.authenticated_get(access_token, "/api/v1/chart/")

    def find_role_id_by_name(self, access_token: str, role_name: str) -> int | None:
        roles = self.list_roles(access_token).get("result", [])
        for role in roles:
            if role.get("name") == role_name:
                return role.get("id")
        return None

    def find_user_id_by_username(self, access_token: str, username: str) -> int | None:
        users = self.list_users(access_token).get("result", [])
        for user in users:
            if user.get("username") == username:
                return user.get("id")
        return None

    def find_user_id_by_email(self, access_token: str, email: str) -> int | None:
        users = self.list_users(access_token).get("result", [])
        for user in users:
            if user.get("email") == email:
                return user.get("id")
        return None

    def create_role(self, access_token: str, csrf_token: str, role_name: str) -> dict[str, Any]:
        return self.authenticated_post(access_token, csrf_token, "/api/v1/security/roles/", {"name": role_name})

    def create_database(
        self,
        access_token: str,
        csrf_token: str,
        *,
        database_name: str,
        sqlalchemy_uri: str,
        expose_in_sqllab: bool = True,
    ) -> dict[str, Any]:
        payload = {
            "database_name": database_name,
            "sqlalchemy_uri": sqlalchemy_uri,
            "configuration_method": "sqlalchemy_form",
            "expose_in_sqllab": expose_in_sqllab,
            "allow_ctas": False,
            "allow_cvas": False,
            "allow_dml": False,
            "allow_run_async": False,
        }
        return self.authenticated_post(access_token, csrf_token, "/api/v1/database/", payload)

    def create_dataset(
        self,
        access_token: str,
        csrf_token: str,
        *,
        database_id: int,
        table_name: str,
        schema: str | None = None,
        sql: str | None = None,
    ) -> dict[str, Any]:
        payload = {"database": database_id, "table_name": table_name}
        if schema:
            payload["schema"] = schema
        if sql:
            payload["sql"] = sql
        return self.authenticated_post(access_token, csrf_token, "/api/v1/dataset/", payload)

    def create_chart(
        self,
        access_token: str,
        csrf_token: str,
        *,
        slice_name: str,
        datasource_id: int,
        datasource_type: str = "table",
        viz_type: str = "table",
        params: dict[str, Any] | None = None,
        dashboards: list[int] | None = None,
    ) -> dict[str, Any]:
        import json

        default_params = {
            "datasource": f"{datasource_id}__{datasource_type}",
            "viz_type": viz_type,
            "query_mode": "aggregate",
            "groupby": [],
            "metrics": ["count"],
            "row_limit": 1000,
            "server_page_length": 10,
            "show_cell_bars": True,
            "table_timestamp_format": "smart_date",
        }
        if params:
            default_params.update(params)
        payload = {
            "slice_name": slice_name,
            "viz_type": viz_type,
            "datasource_id": datasource_id,
            "datasource_type": datasource_type,
            "params": json.dumps(default_params),
        }
        if dashboards:
            payload["dashboards"] = dashboards
        return self.authenticated_post(access_token, csrf_token, "/api/v1/chart/", payload)

    def create_user(
        self,
        access_token: str,
        csrf_token: str,
        *,
        username: str,
        first_name: str,
        last_name: str,
        email: str,
        password: str,
        role_ids: list[int],
        active: bool = True,
    ) -> dict[str, Any]:
        payload = {
            "username": username,
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "password": password,
            "roles": role_ids,
            "active": active,
        }
        return self.authenticated_post(access_token, csrf_token, "/api/v1/security/users/", payload)

    def update_user(
        self,
        access_token: str,
        csrf_token: str,
        user_id: int,
        *,
        username: str,
        first_name: str,
        last_name: str,
        email: str,
        role_ids: list[int],
        password: str | None = None,
        active: bool = True,
    ) -> dict[str, Any]:
        payload = {
            "username": username,
            "first_name": first_name,
            "last_name": last_name,
            "email": email,

            "roles": role_ids,
            "active": active,
        }
        if password is not None:
            payload["password"] = password
        return self.authenticated_put(access_token, csrf_token, f"/api/v1/security/users/{user_id}", payload)

    def authenticated_get(self, access_token: str, path: str) -> dict[str, Any]:
        url = self._url(path)
        headers = {"Authorization": f"Bearer {access_token}", **outbound_context_headers()}
        started_at = time.perf_counter()
        try:
            response = httpx.get(url, headers=headers, timeout=self.timeout, follow_redirects=False)
            log.info("superset_http_call", extra=_trace_extra(base_url=self.base_url, method="get", path=path, status_code=response.status_code, duration_seconds=time.perf_counter() - started_at))
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            log.warning("superset_authenticated_get_failed", extra={"base_url": self.base_url, "path": path, "error": str(exc)})
            raise SupersetClientError(str(exc)) from exc

    def authenticated_post(self, access_token: str, csrf_token: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._authenticated_write("post", access_token, csrf_token, path, payload)

    def authenticated_put(self, access_token: str, csrf_token: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._authenticated_write("put", access_token, csrf_token, path, payload)

    def _authenticated_write(self, method: str, access_token: str, csrf_token: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = self._url(path)
        headers = {
            "Authorization": f"Bearer {access_token}",
            "X-CSRFToken": csrf_token,
            "Content-Type": "application/json",
            **outbound_context_headers(),
        }
        started_at = time.perf_counter()
        try:
            request = httpx.post if method == "post" else httpx.put
            response = request(url, headers=headers, json=payload, cookies=self._cookies, timeout=self.timeout, follow_redirects=False)
            log.info("superset_http_call", extra=_trace_extra(base_url=self.base_url, method=method, path=path, status_code=response.status_code, duration_seconds=time.perf_counter() - started_at))
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            log.warning("superset_authenticated_write_failed", extra={"base_url": self.base_url, "path": path, "method": method, "error": str(exc)})
            raise SupersetClientError(str(exc)) from exc
