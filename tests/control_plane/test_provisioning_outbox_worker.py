import pytest
from unittest import mock

from scripts import provisioning_outbox_worker as worker


def test_run_once_closes_database_session():
    db = mock.Mock()
    with mock.patch.object(worker, "SessionLocal", return_value=db) as session_factory, mock.patch.object(
        worker, "dispatch_pending_provisioning_outbox_events", return_value=3
    ) as dispatch:
        assert worker.run_once(limit=7) == 3

    session_factory.assert_called_once_with()
    dispatch.assert_called_once_with(db, limit=7)
    db.close.assert_called_once_with()


def test_main_once_runs_one_configured_poll(monkeypatch):
    run_once = mock.Mock(return_value=2)
    monkeypatch.setattr(worker, "run_once", run_once)
    worker.main(["--once", "--limit", "7"])
    run_once.assert_called_once_with(limit=7)


def test_main_exits_after_bounded_consecutive_poll_failures(monkeypatch):
    run_once = mock.Mock(side_effect=RuntimeError("database unavailable"))
    monkeypatch.setattr(worker, "run_once", run_once)

    with pytest.raises(RuntimeError, match="database unavailable"):
        worker.main(["--interval-seconds", "0.001", "--max-consecutive-failures", "2"])

    assert run_once.call_count == 2
