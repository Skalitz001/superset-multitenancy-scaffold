import pytest

from src.control_plane.app.provisioning.private_files import write_private_text


def test_write_private_text_restricts_existing_directory_and_file_modes(tmp_path):
    output_dir = tmp_path / "tenant"
    output_dir.mkdir(mode=0o755)
    output_path = output_dir / "config.py"
    output_path.write_text("old")
    output_path.chmod(0o644)

    write_private_text(output_path, "secret")

    assert output_dir.stat().st_mode & 0o777 == 0o700
    assert output_path.stat().st_mode & 0o777 == 0o600
    assert output_path.read_text() == "secret"


def test_write_private_text_replaces_symlink_without_modifying_target(tmp_path):
    target = tmp_path / "target"
    target.write_text("do not replace")
    output_dir = tmp_path / "tenant"
    output_dir.mkdir()
    output_path = output_dir / "config.py"
    output_path.symlink_to(target)

    write_private_text(output_path, "secret")

    assert not output_path.is_symlink()
    assert output_path.read_text() == "secret"
    assert target.read_text() == "do not replace"


def test_write_private_text_rejects_symlinked_directory(tmp_path):
    target_dir = tmp_path / "target"
    target_dir.mkdir()
    output_dir = tmp_path / "tenant"
    output_dir.symlink_to(target_dir, target_is_directory=True)

    with pytest.raises(ValueError, match="symlinked private directory"):
        write_private_text(output_dir / "config.py", "secret")
