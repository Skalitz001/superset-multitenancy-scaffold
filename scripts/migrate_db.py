from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from src.control_plane.app.db.session import engine


def main() -> None:
    command.upgrade(Config("alembic.ini"), "head")
    inspector = inspect(engine)
    print("Alembic migration complete")
    print("tables=" + ",".join(sorted(inspector.get_table_names())))


if __name__ == "__main__":
    main()
