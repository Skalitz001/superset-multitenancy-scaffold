"""Template for tenant-specific Superset configuration.

Rendered copies should not be committed if they contain secrets.
"""

import os

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = os.environ["SUPERSET_METADATA_DATABASE_URI"]
SUPERSET_WEBSERVER_PORT = int(os.environ.get("SUPERSET_WEBSERVER_PORT", "8088"))

# Future: configure OIDC/SSO and custom SecurityManager here.
# AUTH_TYPE = AUTH_OAUTH
# CUSTOM_SECURITY_MANAGER = TenantAwareSecurityManager
