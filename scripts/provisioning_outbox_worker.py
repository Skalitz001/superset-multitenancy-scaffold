import argparse
import logging
import signal
from threading import Event

from src.control_plane.app.api.routes import dispatch_pending_provisioning_outbox_events
from src.control_plane.app.db.session import SessionLocal


log = logging.getLogger("control_plane.provisioning_outbox_worker")


def run_once(*, limit: int = 10) -> int:
    db = SessionLocal()
    try:
        return dispatch_pending_provisioning_outbox_events(db, limit=limit)
    finally:
        db.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Replay durable control-plane outbox events.")
    parser.add_argument(
        "--interval-seconds",
        type=float,
        default=5.0,
        help="Seconds between polling passes when --once is not set (default: 5)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum events inspected per polling pass (default: 10)",
    )
    parser.add_argument("--once", action="store_true", help="Process one polling pass and exit")
    parser.add_argument(
        "--max-consecutive-failures",
        type=int,
        default=5,
        help="Exit after this many consecutive poll failures so the supervisor can restart the worker (default: 5)",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if args.interval_seconds <= 0:
        parser.error("--interval-seconds must be greater than zero")
    if not 1 <= args.limit <= 100:
        parser.error("--limit must be between 1 and 100")
    if args.max_consecutive_failures < 1:
        parser.error("--max-consecutive-failures must be at least one")

    stop_requested = Event()
    consecutive_failures = 0

    def request_stop(_signum, _frame) -> None:
        stop_requested.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    while True:
        try:
            dispatched = run_once(limit=args.limit)
        except Exception:
            consecutive_failures += 1
            log.exception("provisioning_outbox_poll_failed", extra={"consecutive_failures": consecutive_failures})
            if args.once or consecutive_failures >= args.max_consecutive_failures:
                raise
        else:
            consecutive_failures = 0
            log.info("provisioning_outbox_poll_complete", extra={"dispatched": dispatched})

        if args.once or stop_requested.wait(args.interval_seconds):
            return


if __name__ == "__main__":
    main()
