import json
import logging
import os
import secrets
import shlex
import shutil
import subprocess
from pathlib import Path
from jinja2 import Environment, FileSystemLoader
from sqlalchemy.engine import make_url

from src.control_plane.app.core.config import get_settings
from src.control_plane.app.core.tenant_routing import (
    build_tenant_network_name,
    build_tenant_url,
    validate_tenant_proxy_container,
)
from src.control_plane.app.provisioning.agent_client import ProvisioningAgentClient, ProvisioningAgentError
from src.control_plane.app.provisioning.private_files import ensure_private_directory, write_private_text

log = logging.getLogger("control_plane.provisioning")

# Define the root of the project relative to this file
PROJECT_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_TEMPLATE_DIR = PROJECT_ROOT / "infra" / "docker"

class DockerProvisioner:
    """Manages isolated per-tenant Apache Superset instance container provisioning."""

    def __init__(self, template_dir: Path | str | None = None, *, allow_agent_delegation: bool = True):
        if template_dir is None:
            self.template_dir = DEFAULT_TEMPLATE_DIR
        else:
            self.template_dir = Path(template_dir)

        self.settings = get_settings()
        self.jinja_env = Environment(loader=FileSystemLoader(str(self.template_dir)))
        self._agent_client: ProvisioningAgentClient | None = None
        if allow_agent_delegation and self._is_production():
            socket_path = getattr(self.settings, "provisioning_agent_socket", "")
            token = getattr(self.settings, "provisioning_agent_token", "")
            if not socket_path or not token:
                raise RuntimeError("Production Docker provisioning requires the restricted provisioning agent")
            self._agent_client = ProvisioningAgentClient(
                socket_path=socket_path,
                token=token,
                timeout_seconds=float(getattr(self.settings, "provisioning_agent_timeout_seconds", 20)),
            )

    def _call_agent(self, operation: str, payload: dict) -> object:
        if self._agent_client is None:
            raise RuntimeError("Provisioning agent is not configured")
        try:
            return self._agent_client.call(operation, payload)
        except ProvisioningAgentError as exc:
            raise RuntimeError(f"Provisioning agent operation failed: {operation}") from exc

    def _base_superset_services(self) -> list[str]:
        raw_services = self.settings.base_superset_services.replace(",", " ")
        return [service for service in raw_services.split() if service]

    def ensure_base_services_running(self) -> None:
        """Start the shared base Superset services required by tenant stacks."""
        if self._agent_client is not None:
            raise RuntimeError("Base Superset service startup must run in the provisioning-agent process")
        if not self.settings.base_superset_auto_start:
            return

        services = self._base_superset_services()
        if not services:
            return

        compose_dir = Path(self.settings.base_superset_compose_dir).expanduser()
        compose_file = compose_dir / self.settings.base_superset_compose_file
        if not compose_file.exists():
            raise RuntimeError(f"Base Superset compose file not found: {compose_file}")

        cmd = ["docker", "compose", "-f", str(compose_file), "up", "-d", *services]
        log.info(f"Ensuring base Superset shared services are running: {' '.join(cmd)}")
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=str(compose_dir))
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() if exc.stderr else str(exc)
            log.error(f"Base Superset shared service startup failed: {detail}")
            raise RuntimeError(f"Base Superset shared service startup failed: {detail}") from exc

    def _tenant_dir_and_compose_file(self, tenant_slug: str) -> tuple[Path, Path]:
        if self._is_production():
            runtime_root = Path(self.settings.tenant_runtime_root).expanduser()
            if not runtime_root.is_absolute():
                raise RuntimeError("TENANT_RUNTIME_ROOT must be an absolute path")
            if runtime_root.is_symlink():
                raise RuntimeError("TENANT_RUNTIME_ROOT must not be a symlink")
            try:
                runtime_root.resolve().relative_to(PROJECT_ROOT)
            except ValueError:
                pass
            else:
                raise RuntimeError("TENANT_RUNTIME_ROOT must be outside the source checkout")
            ensure_private_directory(runtime_root)
        else:
            runtime_root = self.template_dir / "tenants"
        tenant_dir = runtime_root / tenant_slug
        return tenant_dir, tenant_dir / "docker-compose.yml"

    def _tenant_network_name(self, resource_slug: str) -> str:
        if not self._is_production():
            return getattr(self.settings, "tenant_proxy_network", "") or "superset_default"
        return build_tenant_network_name(resource_slug)

    def _proxy_container_name(self) -> str:
        value = getattr(self.settings, "tenant_proxy_container", "")
        if not isinstance(value, str):
            value = ""
        try:
            return validate_tenant_proxy_container(value)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

    def _connect_proxy_to_tenant_network(self, network_name: str) -> None:
        proxy_container = self._proxy_container_name()
        cmd = ["docker", "network", "connect", network_name, proxy_container]
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True)
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() if exc.stderr else str(exc)
            lowered = detail.lower()
            if "already exists" not in lowered and "already connected" not in lowered:
                raise RuntimeError(f"Failed to attach proxy to tenant network {network_name}: {detail}") from exc
            log.info("Proxy is already attached to tenant network %s", network_name)

    def _disconnect_proxy_from_tenant_network(self, network_name: str) -> None:
        proxy_container = self._proxy_container_name()
        cmd = ["docker", "network", "disconnect", "-f", network_name, proxy_container]
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True)
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() if exc.stderr else str(exc)
            lowered = detail.lower()
            if any(marker in lowered for marker in ("not connected", "no such network", "not found")):
                log.info("Proxy was not attached to tenant network %s", network_name)
                return
            raise RuntimeError(f"Failed to detach proxy from tenant network {network_name}: {detail}") from exc

    def _is_production(self) -> bool:
        return self.settings.app_env.lower() in {"prod", "production"}

    def _tenant_secret_env_file(self, resource_slug: str) -> Path:
        secret_dir = Path(self.settings.tenant_secret_env_dir).expanduser()
        if not secret_dir.is_absolute():
            raise RuntimeError("TENANT_SECRET_ENV_DIR must be an absolute path")
        if not resource_slug or Path(resource_slug).name != resource_slug:
            raise ValueError("Unsafe tenant resource slug for secret env file")
        return secret_dir / f"{resource_slug}.env"

    def _validate_production_secret_env_file(
        self,
        secret_env_file: Path,
        *,
        expected_instance_id: int,
        expected_database_name: str | None = None,
    ) -> None:
        values: dict[str, str] = {}
        for raw_line in secret_env_file.read_text().splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            name, separator, value = line.partition("=")
            if separator and name.strip():
                values[name.strip()] = value.strip().strip("\"")
        required = {
            "SUPERSET_SECRET_KEY",
            "SUPERSET_GUEST_TOKEN_JWT_SECRET",
            "SUPERSET_METADATA_DATABASE_URI",
            "CONTROL_PLANE_SERVICE_TOKEN",
            "SUPERSET_ADMIN_PASSWORD",
        }
        missing = sorted(name for name in required if not values.get(name))
        if missing:
            raise RuntimeError("Production tenant secret env file is missing required values: " + ", ".join(missing))
        legacy_names = sorted(
            name for name in ("CONTROL_PLANE_API_KEY", "CONTROL_PLANE_SERVICE_API_KEY") if name in values
        )
        if legacy_names:
            raise RuntimeError(
                "Production tenant secret env file must not include legacy control-plane API keys: "
                + ", ".join(legacy_names)
            )
        service_token = values["CONTROL_PLANE_SERVICE_TOKEN"]
        if len(service_token) < 32 or any(character in service_token for character in "\r\n"):
            raise RuntimeError("Production tenant secret env file contains an invalid service token")
        if isinstance(expected_instance_id, bool) or not isinstance(expected_instance_id, int) or expected_instance_id <= 0:
            raise RuntimeError("Production provisioning requires a registered instance ID")
        if expected_database_name is None:
            return
        metadata_uri = values["SUPERSET_METADATA_DATABASE_URI"]
        try:
            metadata_url = make_url(metadata_uri)
        except Exception as exc:
            raise RuntimeError("Production tenant metadata URI is invalid") from exc
        if metadata_url.drivername not in {"postgresql", "postgresql+psycopg", "postgresql+psycopg2"}:
            raise RuntimeError("Production tenant metadata URI must use PostgreSQL")
        if not metadata_url.host or not metadata_url.username or not metadata_url.password:
            raise RuntimeError("Production tenant metadata URI must include a host and dedicated credentials")
        if metadata_url.database != expected_database_name:
            raise RuntimeError("Production tenant metadata URI database does not match the registered instance")
        if metadata_url.host.strip().lower() in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}:
            raise RuntimeError("Production tenant metadata URI must not target a local host")
        provisioning_user = getattr(self.settings, "tenant_database_user", "")
        provisioning_password = getattr(self.settings, "tenant_database_password", "")
        if not isinstance(provisioning_user, str):
            provisioning_user = ""
        if not isinstance(provisioning_password, str):
            provisioning_password = ""
        if metadata_url.username.strip().lower() in {"postgres", "superset", provisioning_user.strip().lower()}:
            raise RuntimeError("Production tenant metadata URI must use a per-instance database user")
        if metadata_url.password in {"postgres", "superset", "password", provisioning_password}:
            raise RuntimeError("Production tenant metadata URI must use a per-instance database password")

    def _run_compose(self, tenant_slug: str, compose_args: list[str], error_context: str) -> None:
        tenant_dir, compose_file = self._tenant_dir_and_compose_file(tenant_slug)
        if not compose_file.exists():
            raise RuntimeError(f"Compose file '{compose_file}' not found for tenant '{tenant_slug}'")

        cmd = [
            "docker", "compose",
            "-p", f"superset-{tenant_slug}",
            "-f", str(compose_file),
            *compose_args,
        ]
        log.info(f"Running docker compose command: {' '.join(cmd)}")
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=str(tenant_dir))
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.strip() if exc.stderr else str(exc)
            log.error(f"{error_context}: {detail}")
            raise RuntimeError(f"{error_context}: {detail}") from exc

    def _get_safe_db_name(self, tenant_slug: str) -> str:
        """Sanitizes the database name to prevent SQL injection.
        
        Replaces hyphens with underscores, only allows alphanumeric and underscore.
        """
        sanitized = tenant_slug.replace("-", "_")
        sanitized = "".join(c for c in sanitized if c.isalnum() or c == "_").lower()
        if not any(c.isalnum() for c in sanitized):
            raise ValueError(f"Unsafe database name generated from slug '{tenant_slug}'")
        db_name = f"superset_{sanitized}"
        if not db_name or not all(c.isalnum() or c == '_' for c in db_name):
            raise ValueError(f"Unsafe database name generated from slug '{tenant_slug}': '{db_name}'")
        return db_name

    def create_database_if_not_exists(self, db_name: str) -> None:
        """Creates database in the shared PostgreSQL container using psql.
        
        Exposed on host port 15432 (user: postgres, password: postgres, overrideable via environment).
        Checks if database exists using a query like:
        SELECT 1 FROM pg_database WHERE datname = '...'
        """
        pg_host = os.environ.get("PGHOST") or os.environ.get("DB_HOST") or "localhost"
        pg_port = os.environ.get("PGPORT") or os.environ.get("DB_PORT") or "15432"
        pg_user = os.environ.get("PGUSER") or os.environ.get("DB_USER") or self.settings.tenant_database_user
        pg_password = os.environ.get("PGPASSWORD") or os.environ.get("DB_PASSWORD") or self.settings.tenant_database_password
        pg_database = os.environ.get("PGDATABASE") or os.environ.get("DB_NAME") or pg_user

        env = os.environ.copy()
        env["PGPASSWORD"] = pg_password

        # Query database existence
        check_query = f"SELECT 1 FROM pg_database WHERE datname = '{db_name}';"
        check_cmd = [
            "psql",
            "-h", pg_host,
            "-p", pg_port,
            "-U", pg_user,
            "-d", pg_database,
            "-tAc", check_query
        ]
        
        log.info(f"Checking database existence for '{db_name}' via psql connection to {pg_host}:{pg_port}")
        try:
            res = subprocess.run(check_cmd, env=env, capture_output=True, text=True, check=True)
            exists = res.stdout.strip() == "1"
        except subprocess.CalledProcessError as exc:
            log.error(f"Error checking if database exists: {exc.stderr.strip() if exc.stderr else str(exc)}")
            raise RuntimeError(f"Failed to check database existence: {exc.stderr.strip() if exc.stderr else str(exc)}")

        if exists:
            log.info(f"Database '{db_name}' already exists. Skipping creation.")
            return

        # Create database
        create_query = f"CREATE DATABASE {db_name};"
        create_cmd = [
            "psql",
            "-h", pg_host,
            "-p", pg_port,
            "-U", pg_user,
            "-d", pg_database,
            "-c", create_query
        ]
        log.info(f"Creating database '{db_name}' via psql connection to {pg_host}:{pg_port}")
        try:
            subprocess.run(create_cmd, env=env, capture_output=True, text=True, check=True)
            log.info(f"Database '{db_name}' created successfully.")
        except subprocess.CalledProcessError as exc:
            log.error(f"Error creating database: {exc.stderr.strip() if exc.stderr else str(exc)}")
            raise RuntimeError(f"Failed to create database: {exc.stderr.strip() if exc.stderr else str(exc)}")

    def provision(
        self,
        tenant_slug: str,
        port: int,
        redis_db: int = 0,
        secret_key: str | None = None,
        admin_password: str | None = None,
        instance_slug: str | None = None,
        instance_id: int | None = None,
    ) -> dict:
        """Provision tenant database, render configuration files, and start docker compose stack."""
        resource_slug = instance_slug or tenant_slug
        production = self._is_production()
        db_name = self._get_safe_db_name(resource_slug)
        if production and (isinstance(instance_id, bool) or not isinstance(instance_id, int) or instance_id <= 0):
            raise RuntimeError("Production provisioning requires a registered instance ID")
        if self._agent_client is not None:
            payload = {"tenant_slug": tenant_slug, "port": port, "redis_db": redis_db}
            if instance_slug is not None:
                payload["instance_slug"] = instance_slug
            if secret_key is not None:
                payload["secret_key"] = secret_key
            if admin_password is not None:
                payload["admin_password"] = admin_password
            if instance_id is not None:
                payload["instance_id"] = instance_id
            return self._call_agent("provision", payload)
        secret_env_file = self._tenant_secret_env_file(resource_slug)
        if production:
            if not secret_env_file.is_file():
                raise RuntimeError(f"Production tenant secret env file is missing: {secret_env_file}")
            if secret_env_file.stat().st_mode & 0o077:
                raise RuntimeError(f"Production tenant secret env file is too permissive: {secret_env_file}")
            try:
                secret_env_file.resolve().relative_to(self.template_dir.resolve())
            except ValueError:
                pass
            else:
                raise RuntimeError("Production tenant secret env file must be outside the generated tenant directory")
            self._validate_production_secret_env_file(
                secret_env_file,
                expected_instance_id=instance_id,
                expected_database_name=db_name,
            )
            if not admin_password:
                raise RuntimeError("Production provisioning requires an explicit Superset admin password")
        log.info(f"Provisioning tenant '{tenant_slug}' as resource '{resource_slug}' on port {port}, redis db {redis_db}")
        self.ensure_base_services_running()
        
        # 1. Create database in shared postgres
        self.create_database_if_not_exists(db_name)

        # 2. Render templates and save configuration files
        tenant_dir, _ = self._tenant_dir_and_compose_file(resource_slug)
        ensure_private_directory(tenant_dir)

        final_secret_key = secret_key or (None if production else secrets.token_hex(32))
        final_admin_password = admin_password or (None if production else secrets.token_urlsafe(12))
        guest_token_secret = None if production else secrets.token_hex(32)

        service_api_key = getattr(self.settings, "control_plane_service_api_key", "")
        if not isinstance(service_api_key, str) or not service_api_key:
            service_api_key = self.settings.control_plane_api_key
        template_vars = {
            "tenant_slug": tenant_slug,
            "instance_slug": resource_slug,
            "instance_id": instance_id,
            "production": production,
            "tenant_secret_env_file": str(secret_env_file),
            "tenant_slug_under": tenant_slug.replace("-", "_"),
            "instance_slug_under": resource_slug.replace("-", "_"),
            "port": port,
            "redis_db": redis_db,
            "redis_host": self.settings.tenant_redis_host,
            "redis_port": self.settings.tenant_redis_port,
            "database_host": self.settings.tenant_database_host,
            "database_port": self.settings.tenant_database_port,
            "database_user": self.settings.tenant_database_user,
            "database_password": self.settings.tenant_database_password,
            "image": self.settings.tenant_superset_image,
            "superset_dev_root": self.settings.tenant_superset_dev_root,
            "control_plane_api_key": self.settings.control_plane_api_key,
            "control_plane_service_api_key": service_api_key,
            "superset_secret_key": final_secret_key,
            "secret_key": final_secret_key,
            "guest_token_secret": guest_token_secret,
            "superset_guest_token_jwt_secret": guest_token_secret,
            "admin_password": final_admin_password,
            "admin_password_shell": shlex.quote(final_admin_password),
            "metadata_db": db_name,
            "metadata_db_name": db_name,
            "tenant_proxy_network": getattr(self.settings, "tenant_proxy_network", ""),
            "tenant_network_name": self._tenant_network_name(resource_slug),
            "tenant_memory_limit": getattr(self.settings, "tenant_memory_limit", "2g"),
            "tenant_init_cpu_limit": getattr(self.settings, "tenant_init_cpu_limit", 1.0),
            "tenant_cpu_limit": getattr(self.settings, "tenant_cpu_limit", 2.0),
            "tenant_pids_limit": getattr(self.settings, "tenant_pids_limit", 512),
        }

        # Render docker-compose.tenant.yml.j2 -> docker-compose.yml
        compose_template = self.jinja_env.get_template("docker-compose.tenant.yml.j2")
        compose_content = compose_template.render(template_vars)
        compose_path = tenant_dir / "docker-compose.yml"
        write_private_text(compose_path, compose_content)

        # Render tenant_superset_config.py.j2 -> superset_config.py
        config_template = self.jinja_env.get_template("tenant_superset_config.py.j2")
        config_content = config_template.render(template_vars)
        config_path = tenant_dir / "superset_config.py"
        write_private_text(config_path, config_content)

        # 3. Spin up docker compose stack
        self._run_compose(resource_slug, ["up", "-d"], "Docker Compose up failed")
        if production:
            self._connect_proxy_to_tenant_network(self._tenant_network_name(resource_slug))

        return {
            "compose_file": str(compose_path),
            "config_file": str(config_path),
            "instance_slug": resource_slug,
            "metadata_db": db_name,
            "superset_secret_key": final_secret_key,
            "admin_password": final_admin_password,
            "url": build_tenant_url(
                instance_slug=resource_slug,
                port=port,
                app_env=self.settings.app_env,
                base_domain=getattr(self.settings, "tenant_base_domain", ""),
            ),
        }

    def start(self, tenant_slug: str) -> None:
        """Start an existing tenant stack without changing its persisted volumes."""
        if self._agent_client is not None:
            self._call_agent("start", {"resource_slug": tenant_slug})
            return
        self.ensure_base_services_running()
        services = [f"superset-{tenant_slug}", f"superset-{tenant_slug}-worker"]
        self._run_compose(
            tenant_slug,
            ["up", "-d", *services],
            f"Docker Compose start failed for tenant '{tenant_slug}'",
        )
        if self._is_production():
            self._connect_proxy_to_tenant_network(self._tenant_network_name(tenant_slug))

    def stop(self, tenant_slug: str) -> None:
        """Stop an existing tenant stack while keeping rendered files and volumes."""
        if self._agent_client is not None:
            self._call_agent("stop", {"resource_slug": tenant_slug})
            return
        services = [f"superset-{tenant_slug}", f"superset-{tenant_slug}-worker"]
        self._run_compose(
            tenant_slug,
            ["stop", *services],
            f"Docker Compose stop failed for tenant '{tenant_slug}'",
        )

    def deprovision(self, tenant_slug: str) -> None:
        """Stop and tear down the docker compose stack for the tenant, and clean up rendered files."""
        if self._agent_client is not None:
            self._call_agent("deprovision", {"resource_slug": tenant_slug})
            return
        tenant_dir, compose_file = self._tenant_dir_and_compose_file(tenant_slug)
        if self._is_production():
            self._disconnect_proxy_from_tenant_network(self._tenant_network_name(tenant_slug))

        if compose_file.exists():
            cmd = [
                "docker", "compose",
                "-p", f"superset-{tenant_slug}",
                "-f", str(compose_file),
                "down", "--remove-orphans", "-v"
            ]
            log.info(f"Deprovisioning tenant '{tenant_slug}': {' '.join(cmd)}")
            try:
                subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=str(tenant_dir))
            except subprocess.CalledProcessError as exc:
                log.error(f"Docker Compose down failed for tenant '{tenant_slug}': {exc.stderr.strip() if exc.stderr else str(exc)}")
                raise RuntimeError(f"Docker Compose down failed: {exc.stderr.strip() if exc.stderr else str(exc)}")
        else:
            log.warning(f"Compose file '{compose_file}' not found for tenant '{tenant_slug}' during deprovisioning.")
            self._remove_labeled_project_resources(tenant_slug)

        # Clean up files and directory
        if tenant_dir.exists():
            log.info(f"Cleaning up tenant configuration directory: {tenant_dir}")
            try:
                shutil.rmtree(tenant_dir)
            except Exception as e:
                log.error(f"Failed to delete directory {tenant_dir}: {e}")

    def _remove_labeled_project_resources(self, tenant_slug: str) -> None:
        project = f"superset-{tenant_slug}"
        label_filter = f"label=com.docker.compose.project={project}"

        def docker_lines(cmd: list[str], context: str) -> list[str]:
            try:
                result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            except subprocess.CalledProcessError as exc:
                detail = exc.stderr.strip() if exc.stderr else str(exc)
                raise RuntimeError(f"{context}: {detail}") from exc
            return [line.strip() for line in result.stdout.splitlines() if line.strip()]

        containers = docker_lines(["docker", "ps", "-aq", "--filter", label_filter], f"Failed to list containers for project '{project}'")
        if containers:
            try:
                subprocess.run(["docker", "rm", "-f", *containers], capture_output=True, text=True, check=True)
            except subprocess.CalledProcessError as exc:
                detail = exc.stderr.strip() if exc.stderr else str(exc)
                raise RuntimeError(f"Failed to remove containers for project '{project}': {detail}") from exc

        volumes = docker_lines(["docker", "volume", "ls", "-q", "--filter", label_filter], f"Failed to list volumes for project '{project}'")
        if volumes:
            try:
                subprocess.run(["docker", "volume", "rm", *volumes], capture_output=True, text=True, check=True)
            except subprocess.CalledProcessError as exc:
                detail = exc.stderr.strip() if exc.stderr else str(exc)
                raise RuntimeError(f"Failed to remove volumes for project '{project}': {detail}") from exc

    def get_containers_status(self, tenant_slug: str) -> dict:
        """Query the running and health status of the tenant compose containers.
        
        Uses: docker compose -p superset-{tenant_slug} -f {compose_file} ps --format json
        Parses JSON output supporting single-item, multiline, or JSON array formats.
        Returns status dictionary with overall status and map of container services to state/health.
        """
        if self._agent_client is not None:
            return self._call_agent("status", {"resource_slug": tenant_slug})

        tenant_dir = self.template_dir / "tenants" / tenant_slug
        compose_file = tenant_dir / "docker-compose.yml"

        if not compose_file.exists():
            return {"status": "stopped", "containers": {}}

        cmd = [
            "docker", "compose",
            "-p", f"superset-{tenant_slug}",
            "-f", str(compose_file),
            "ps", "--format", "json"
        ]

        log.info(f"Querying container status for tenant '{tenant_slug}'")
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=str(tenant_dir))
        except subprocess.CalledProcessError as exc:
            log.error(f"Failed to query container status: {exc.stderr.strip() if exc.stderr else str(exc)}")
            return {"status": "error", "error": exc.stderr.strip() if exc.stderr else str(exc), "containers": {}}

        stdout_str = res.stdout.strip()
        if not stdout_str:
            return {"status": "stopped", "containers": {}}

        # Parse JSON output carefully
        raw_containers = []
        try:
            parsed = json.loads(stdout_str)
            if isinstance(parsed, list):
                raw_containers = parsed
            elif isinstance(parsed, dict):
                raw_containers = [parsed]
        except json.JSONDecodeError:
            # Maybe newline-delimited JSON objects
            for line in stdout_str.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    raw_containers.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    log.warning(f"Failed to parse line '{line}' as JSON: {exc}")

        # Normalize keys and build detailed map
        containers_map = {}
        for c in raw_containers:
            name = c.get("Name") or c.get("name") or ""
            service = c.get("Service") or c.get("service") or ""
            state = c.get("State") or c.get("state") or ""
            health = c.get("Health") or c.get("health") or ""
            
            if service:
                containers_map[service] = {
                    "name": name,
                    "state": state,
                    "health": health
                }

        # Determine overall status
        web_service = f"superset-{tenant_slug}"
        
        # Check running containers
        running_services = []
        for service, info in containers_map.items():
            if "running" in info["state"].lower():
                running_services.append(service)

        if not running_services:
            overall_status = "stopped"
        else:
            web_info = containers_map.get(web_service)
            if web_info:
                web_state = web_info["state"].lower()
                web_health = web_info["health"].lower()

                if "running" in web_state:
                    if "healthy" in web_health:
                        overall_status = "active"
                    elif "unhealthy" in web_health:
                        overall_status = "suspended"
                    elif "starting" in web_health:
                        overall_status = "provisioning"
                    else:
                        # Empty health means running without health checks or checking in progress
                        overall_status = "active"
                else:
                    overall_status = "provisioning"
            else:
                # Web server is not running but worker/init is running
                overall_status = "provisioning"

        return {
            "status": overall_status,
            "containers": containers_map
        }
