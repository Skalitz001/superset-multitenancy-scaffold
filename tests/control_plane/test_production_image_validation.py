import pytest

from scripts.validate_production_images import validate_image_references


DIGEST = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def _references(**overrides):
    values = {
        "CONTROL_PLANE_IMAGE": f"registry.example/control-plane@{DIGEST}",
        "PROXY_IMAGE": f"caddy@{DIGEST}",
        "TENANT_SUPERSET_IMAGE": f"registry.example/superset@{DIGEST}",
    }
    values.update(overrides)
    return values


def test_production_image_references_require_all_immutable_digests():
    validate_image_references(_references())


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CONTROL_PLANE_IMAGE", "registry.example/control-plane:2026.07.03"),
        ("PROXY_IMAGE", "caddy:2.9"),
        ("TENANT_SUPERSET_IMAGE", ""),
    ],
)
def test_production_image_references_reject_mutable_or_missing_values(name, value):
    with pytest.raises(ValueError, match=name):
        validate_image_references(_references(**{name: value}))
