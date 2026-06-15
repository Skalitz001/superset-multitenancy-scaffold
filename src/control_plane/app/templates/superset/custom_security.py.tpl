"""Tenant-aware Superset SecurityManager template.

This is a starting point for future Superset integration. Copy/render this into a
place importable by tenant Superset instances, then enable it from superset_config.py.
"""

from superset.security import SupersetSecurityManager


class TenantAwareSecurityManager(SupersetSecurityManager):
    """Future extension point for OIDC role/tenant mapping.

    Planned responsibilities:
    - Map external IdP groups/claims to Superset roles.
    - Prevent role escalation inside tenant Superset instances.
    - Keep Superset user profile synchronized with control plane.
    """

    pass
