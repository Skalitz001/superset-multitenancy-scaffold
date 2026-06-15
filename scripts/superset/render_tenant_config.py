#!/usr/bin/env python3
from pathlib import Path
import argparse


def render(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace("{{ " + key + " }}", value)
    return template


def main():
    parser = argparse.ArgumentParser(description="Render tenant Superset config from template")
    parser.add_argument("tenant_slug")
    parser.add_argument("--port", default="8088")
    parser.add_argument("--output-dir", default="config/superset")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[2]
    template_path = root / "src/control_plane/app/templates/superset/superset_config.py.tpl"
    output_dir = root / args.output_dir / args.tenant_slug
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "superset_config.py"

    content = render(template_path.read_text(), {"tenant_slug": args.tenant_slug, "port": args.port})
    output_path.write_text(content)
    print(output_path)


if __name__ == "__main__":
    main()
