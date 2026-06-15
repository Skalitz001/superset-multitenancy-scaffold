# Logging and Audit Policy

The control plane uses two rotating log streams:

1. Application log: `logs/control-plane.log`
2. Audit log: `logs/audit.log`

Audit events must be written for:

- user creation/update/disable
- role assignment/removal
- tenant creation/update/suspension
- Superset instance provisioning/suspension/deletion
- quota changes
- privileged monitoring access

Never log secrets, passwords, database credentials, API tokens, or Superset secret keys.
