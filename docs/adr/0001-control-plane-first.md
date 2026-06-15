# ADR 0001: Control-plane-first architecture

## Status
Accepted

## Decision
Build a separate multitenancy control plane around Apache Superset rather than modifying Superset core first.

## Reasons
- Keeps local Superset dev environment close to upstream.
- Allows tenant/user/role/instance lifecycle management outside Superset.
- Reduces upgrade risk.
- Allows dedicated-instance, shared-instance, or hybrid models later.

## Consequences
- Control plane must sync identity/roles with Superset.
- Provisioning automation becomes a first-class service.
- Security tests must verify both control-plane hierarchy and Superset isolation.
