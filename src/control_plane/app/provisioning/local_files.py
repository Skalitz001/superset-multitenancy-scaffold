from pathlib import Path

from src.control_plane.app.provisioning.private_files import ensure_private_directory, write_private_text


PROJECT_ROOT = Path(__file__).resolve().parents[4]
TEMPLATE_PATH = PROJECT_ROOT / "src/control_plane/app/templates/superset/superset_config.py.tpl"


def render_template(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace("{{ " + key + " }}", value)
    return template


def write_tenant_superset_config(*, tenant_slug: str, port: int = 8088) -> Path:
    output_dir = PROJECT_ROOT / "config/superset" / tenant_slug
    ensure_private_directory(output_dir)
    output_path = output_dir / "superset_config.py"
    content = render_template(TEMPLATE_PATH.read_text(), {"tenant_slug": tenant_slug, "port": str(port)})
    write_private_text(output_path, content)
    return output_path
