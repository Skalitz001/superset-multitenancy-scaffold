"""Generated Superset config for tenant: {{ tenant_slug }}.

Do not commit generated tenant configs if they contain secrets.
"""

import os

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = os.environ["SUPERSET_METADATA_DATABASE_URI"]
SUPERSET_WEBSERVER_PORT = int(os.environ.get("SUPERSET_WEBSERVER_PORT", "{{ port }}"))

FEATURE_FLAGS = {
    "EMBEDDED_SUPERSET": True,
    "DASHBOARD_RBAC": True,
}

# Future OIDC/custom security manager hook:
# from custom_security import TenantAwareSecurityManager
# CUSTOM_SECURITY_MANAGER = TenantAwareSecurityManager
