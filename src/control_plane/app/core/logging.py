import logging
import logging.config
from pathlib import Path

from pythonjsonlogger import jsonlogger

from .config import get_settings


class JsonFormatter(jsonlogger.JsonFormatter):
    def add_fields(self, log_record, record, message_dict):
        super().add_fields(log_record, record, message_dict)
        log_record.setdefault("level", record.levelname)
        log_record.setdefault("logger", record.name)


def configure_logging() -> None:
    settings = get_settings()
    log_dir = Path(settings.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "json": {
                    "()": JsonFormatter,
                    "fmt": "%(asctime)s %(level)s %(name)s %(message)s",
                },
                "console": {
                    "format": "%(asctime)s %(levelname)s [%(name)s] %(message)s",
                },
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "console",
                    "level": settings.log_level,
                },
                "app_file": {
                    "class": "logging.handlers.RotatingFileHandler",
                    "filename": str(log_dir / "control-plane.log"),
                    "maxBytes": 5_000_000,
                    "backupCount": 5,
                    "formatter": "json",
                    "level": settings.log_level,
                },
                "audit_file": {
                    "class": "logging.handlers.RotatingFileHandler",
                    "filename": str(log_dir / "audit.log"),
                    "maxBytes": 5_000_000,
                    "backupCount": 10,
                    "formatter": "json",
                    "level": "INFO",
                },
            },
            "loggers": {
                "control_plane": {"handlers": ["console", "app_file"], "level": settings.log_level, "propagate": False},
                "audit": {"handlers": ["audit_file"], "level": "INFO", "propagate": False},
            },
            "root": {"handlers": ["console", "app_file"], "level": settings.log_level},
        }
    )
