import os
import re
from collections.abc import Mapping


IMAGE_ENV_NAMES = ("CONTROL_PLANE_IMAGE", "PROXY_IMAGE", "TENANT_SUPERSET_IMAGE")
IMMUTABLE_IMAGE_REFERENCE = re.compile(r"^[^@\s]+@sha256:[0-9a-f]{64}$")


def validate_image_references(image_references: Mapping[str, str]) -> None:
    failures = []
    for name in IMAGE_ENV_NAMES:
        value = image_references.get(name, "").strip()
        if not value:
            failures.append(f"{name} must be set")
        elif not IMMUTABLE_IMAGE_REFERENCE.fullmatch(value):
            failures.append(f"{name} must use an immutable sha256 digest")
    if failures:
        raise ValueError("Invalid production image references: " + "; ".join(failures))


def main() -> None:
    references = {name: os.environ.get(name, "") for name in IMAGE_ENV_NAMES}
    validate_image_references(references)
    for name, value in references.items():
        print(f"{name}={value}")


if __name__ == "__main__":
    main()
