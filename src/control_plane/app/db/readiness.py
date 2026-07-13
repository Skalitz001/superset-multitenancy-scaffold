from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection


PROJECT_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG_PATH = PROJECT_ROOT / "alembic.ini"


def database_schema_revision_state(connection: Connection) -> tuple[tuple[str, ...], tuple[str, ...]]:
    config = Config(str(ALEMBIC_CONFIG_PATH))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    scripts = ScriptDirectory.from_config(config)
    current_heads = tuple(sorted(MigrationContext.configure(connection).get_current_heads()))
    expected_heads = tuple(sorted(scripts.get_heads()))
    return current_heads, expected_heads
