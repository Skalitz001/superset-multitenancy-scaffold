import logging
from dataclasses import dataclass

log = logging.getLogger("control_plane.provisioning")


@dataclass(frozen=True)
class ProvisioningPlan:
    tenant_slug: str
    deployment_type: str
    superset_url: str
    metadata_db_name: str
    config_path: str


class SupersetProvisioner:
    """Initial provisioning abstraction.

    MVP behavior is intentionally dry-run only. The next step is to wire this to
    Docker Compose or Kubernetes and execute Superset bootstrap commands.
    """

    def build_plan(self, *, tenant_slug: str, deployment_type: str = "dedicated") -> ProvisioningPlan:
        safe_slug = tenant_slug.replace("_", "-").lower()
        return ProvisioningPlan(
            tenant_slug=safe_slug,
            deployment_type=deployment_type,
            superset_url=f"http://{safe_slug}.localhost:8088",
            metadata_db_name=f"superset_{safe_slug.replace('-', '_')}",
            config_path=f"config/superset/{safe_slug}/superset_config.py",
        )

    def dry_run(self, plan: ProvisioningPlan) -> dict:
        log.info("superset_provisioning_plan_created", extra={"tenant_slug": plan.tenant_slug, "url": plan.superset_url})
        return {
            "tenant_slug": plan.tenant_slug,
            "deployment_type": plan.deployment_type,
            "superset_url": plan.superset_url,
            "metadata_db_name": plan.metadata_db_name,
            "config_path": plan.config_path,
            "commands": [
                f"createdb {plan.metadata_db_name}",
                "superset db upgrade",
                "superset init",
            ],
        }
