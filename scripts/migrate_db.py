from sqlalchemy import inspect, text

from src.control_plane.app.db.session import Base, engine
from src.control_plane.app.models import entities  # noqa: F401 - registers SQLAlchemy models


def add_postgres_status_values() -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        enum_exists = conn.execute(
            text("select 1 from pg_type where typname = 'status'")
        ).scalar_one_or_none()
        if enum_exists:
            conn.execute(text("alter type status add value if not exists 'requested'"))


def main() -> None:
    add_postgres_status_values()
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    print("Migration helper complete")
    print("tables=" + ",".join(sorted(inspector.get_table_names())))


if __name__ == "__main__":
    main()
