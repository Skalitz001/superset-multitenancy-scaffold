import json
import time

from src.control_plane.app.db.session import SessionLocal
from src.control_plane.app.integrations.superset_client import SupersetClient, SupersetClientError
from src.control_plane.app.models.entities import InstanceHealthCheck, Status, SupersetInstance

CHECKED_STATUSES = {Status.requested, Status.provisioning, Status.active, Status.suspended}


def main() -> None:
    db = SessionLocal()
    try:
        instances = db.query(SupersetInstance).filter(SupersetInstance.status.in_(CHECKED_STATUSES)).all()
        for instance in instances:
            started = time.monotonic()
            try:
                detail = SupersetClient(instance.url).health()
                status = "ok"
            except SupersetClientError as exc:
                detail = {"error": str(exc)}
                status = "error"
            check = InstanceHealthCheck(
                instance_id=instance.id,
                tenant_id=instance.tenant_id,
                status=status,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail_json=json.dumps(detail, sort_keys=True),
            )
            db.add(check)
            print(f"instance_id={instance.id} status={status} url={instance.url}")
        db.commit()
        print(f"checked={len(instances)}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
