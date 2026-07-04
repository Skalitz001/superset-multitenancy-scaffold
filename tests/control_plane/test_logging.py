from types import SimpleNamespace

from src.control_plane.app.core import logging as logging_config


def test_configure_logging_emits_structured_stdout(monkeypatch, tmp_path):
    captured = {}

    def capture_dict_config(config):
        captured.update(config)

    monkeypatch.setattr(
        logging_config,
        "get_settings",
        lambda: SimpleNamespace(log_dir=str(tmp_path / "logs"), log_level="INFO"),
    )
    monkeypatch.setattr(logging_config.logging.config, "dictConfig", capture_dict_config)

    logging_config.configure_logging()

    console_handler = captured["handlers"]["console"]
    assert console_handler["formatter"] == "json"
    assert console_handler["stream"] == "ext://sys.stdout"
    assert captured["loggers"]["control_plane"]["handlers"] == ["console", "app_file"]
    assert captured["root"]["handlers"] == ["console", "app_file"]
