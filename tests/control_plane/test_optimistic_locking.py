import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from src.control_plane.app.db.session import Base
from src.control_plane.app.main import stale_data_error_handler
from src.control_plane.app.models.entities import Status, SupersetInstance, Tenant


def test_superset_instance_rejects_stale_concurrent_update(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'locking.db'}")
    Base.metadata.create_all(bind=engine)
    testing_session = sessionmaker(bind=engine, autoflush=False)

    with testing_session() as setup_session:
        tenant = Tenant(name="Tenant", slug="tenant")
        setup_session.add(tenant)
        setup_session.flush()
        instance = SupersetInstance(
            tenant_id=tenant.id,
            url="https://tenant.example.com",
            status=Status.active,
        )
        setup_session.add(instance)
        setup_session.commit()
        instance_id = instance.id

    first_session = testing_session()
    stale_session = testing_session()
    try:
        first_instance = first_session.get(SupersetInstance, instance_id)
        stale_instance = stale_session.get(SupersetInstance, instance_id)
        assert first_instance is not None
        assert stale_instance is not None
        assert first_instance.row_version == stale_instance.row_version == 1

        first_instance.status = Status.suspended
        first_session.commit()
        assert first_instance.row_version == 2

        stale_instance.status = Status.disabled
        with pytest.raises(StaleDataError):
            stale_session.commit()
        stale_session.rollback()

        stale_session.expire_all()
        persisted = stale_session.get(SupersetInstance, instance_id)
        assert persisted is not None
        assert persisted.status == Status.suspended
        assert persisted.row_version == 2
    finally:
        first_session.close()
        stale_session.close()
        engine.dispose()


def test_stale_data_error_is_reported_as_conflict():
    response = asyncio.run(stale_data_error_handler(None, StaleDataError("database detail")))

    assert response.status_code == 409
    assert response.body == b'{"detail":"Resource changed during this request; reload it and retry"}'
