from src.control_plane.app.core.config import Settings
from src.control_plane.app.db.session import build_engine_options


def test_postgresql_engine_options_bound_pool_and_queries():
    settings = Settings(
        database_url="postgresql+psycopg://control:secret@database:5432/control",
        database_pool_size=12,
        database_max_overflow=4,
        database_pool_timeout_seconds=17,
        database_pool_recycle_seconds=900,
        database_connect_timeout_seconds=8,
        database_statement_timeout_ms=25000,
    )

    assert build_engine_options(settings) == {
        "connect_args": {
            "connect_timeout": 8,
            "options": "-c statement_timeout=25000",
        },
        "pool_pre_ping": True,
        "pool_size": 12,
        "max_overflow": 4,
        "pool_timeout": 17,
        "pool_recycle": 900,
    }


def test_sqlite_engine_options_do_not_use_queue_pool_arguments():
    settings = Settings(database_url="sqlite://")

    assert build_engine_options(settings) == {
        "connect_args": {"check_same_thread": False},
        "pool_pre_ping": True,
    }
