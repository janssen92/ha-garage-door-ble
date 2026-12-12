from pathlib import Path

import pytest

from custom_components.garage_door_ble.drive_lib import config


def test_resolve_config_dir_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(config.ENV_VAR_CONFIG_DIR, str(tmp_path / "env-dir"))
    override_dir = tmp_path / "override-dir"
    assert config.resolve_config_dir(override_dir) == override_dir.expanduser().resolve()


def test_resolve_config_dir_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(config.ENV_VAR_CONFIG_DIR, raising=False)
    monkeypatch.setenv(config.ENV_VAR_CONFIG_DIR, str(tmp_path / "env-dir"))
    monkeypatch.chdir(tmp_path)
    assert config.resolve_config_dir() == (tmp_path / "env-dir").expanduser().resolve()


def test_resolve_config_dir_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(config.ENV_VAR_CONFIG_DIR, raising=False)
    assert config.resolve_config_dir() == Path.home() / ".hoermoles"


def test_resolve_config_dir_expands_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(config.ENV_VAR_CONFIG_DIR, raising=False)
    assert config.resolve_config_dir("~/some-dir") == (Path.home() / "some-dir").resolve()


def test_resolve_config_dir_ignores_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(config.ENV_VAR_CONFIG_DIR, raising=False)
    (tmp_path / ".env").write_text(f"{config.ENV_VAR_CONFIG_DIR}={tmp_path / 'from-dotenv'}\n")
    monkeypatch.chdir(tmp_path)
    assert config.resolve_config_dir() == Path.home() / ".hoermoles"
