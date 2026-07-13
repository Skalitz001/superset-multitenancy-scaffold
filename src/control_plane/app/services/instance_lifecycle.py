from src.control_plane.app.models.entities import Status


INSTANCE_STATUS_TRANSITIONS: dict[Status, frozenset[Status]] = {
    Status.requested: frozenset({Status.provisioning, Status.disabled, Status.deleted}),
    Status.provisioning: frozenset({Status.active, Status.disabled, Status.deleted}),
    Status.active: frozenset({Status.suspended, Status.disabled, Status.deleted}),
    Status.suspended: frozenset({Status.active, Status.disabled, Status.deleted}),
    Status.disabled: frozenset({Status.active, Status.deleted}),
    Status.deleted: frozenset(),
}


def allowed_instance_transitions(current_status: Status) -> frozenset[Status]:
    return INSTANCE_STATUS_TRANSITIONS[current_status]
