# Settings file service: defaults, round trip, bad files, atomic write
import json
import os
import stat
from pathlib import Path

import pytest

from backend.config import app_config
from backend.config.app_config import (
    AppConfig,
    ConfigError,
    get_config,
    load_config,
    reload_config,
    save_config,
)

ROOT = Path(__file__).resolve().parents[1]


def test_missing_file_means_phase1_defaults(tmp_path):
    config = load_config(tmp_path / "none.json")
    assert config.setup_completed is False
    assert config.token_store == "redis"
    assert config.data_storage.engine == "env"
    assert config.encryption.enabled is False
    assert config.login.passphrase is False


def test_save_then_load_round_trip(tmp_path):
    path = tmp_path / "data" / "config.json"  # folder is created
    config = AppConfig(setup_completed=True, token_store="localkv")
    config.security.lock_minutes = 10
    save_config(config, path)

    loaded = load_config(path)
    assert loaded == config
    assert loaded.security.lock_minutes == 10


def test_saved_file_is_private_and_leaves_no_temp(tmp_path):
    path = tmp_path / "config.json"
    save_config(AppConfig(), path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["config.json"]


def test_failed_write_keeps_old_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    save_config(AppConfig(setup_completed=True), path)

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(app_config.os, "replace", boom)
    with pytest.raises(OSError):
        save_config(AppConfig(setup_completed=False), path)

    assert load_config(path).setup_completed is True
    assert [p.name for p in tmp_path.iterdir()] == ["config.json"]


def test_broken_json_is_an_error_not_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ not json")
    with pytest.raises(ConfigError):
        load_config(path)


@pytest.mark.parametrize(
    "content",
    [
        {"version": 99},
        {},
        {"version": 1, "token_store": "carrier-pigeon"},
        {"version": 1, "securty": {}},  # typo in a key
        {"version": 1, "security": {"otp_max_attempts": 0}},
        [1, 2],
    ],
)
def test_invalid_content_is_rejected(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(content))
    with pytest.raises(ConfigError):
        load_config(path)


def test_partial_file_fills_in_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"version": 1, "setup_completed": True}))
    config = load_config(path)
    assert config.setup_completed is True
    assert config.security.otp_max_attempts == 3


def test_example_file_is_valid():
    config = load_config(ROOT / "config.example.json")
    assert config.token_store == "localkv"
    assert config.data_storage.engine == "sqlcipher"


def test_env_var_chooses_the_file(tmp_path, monkeypatch):
    path = tmp_path / "custom.json"
    save_config(AppConfig(setup_completed=True), path)
    monkeypatch.setenv(app_config.PATH_ENV_VAR, str(path))
    assert load_config().setup_completed is True


def test_get_config_is_cached_until_reload(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    save_config(AppConfig(), path)
    monkeypatch.setenv(app_config.PATH_ENV_VAR, str(path))
    monkeypatch.setattr(app_config, "_cached", None)

    assert get_config().setup_completed is False
    save_config(AppConfig(setup_completed=True), path)
    assert get_config().setup_completed is False  # still cached
    assert reload_config().setup_completed is True


def test_data_folder_is_git_ignored():
    ignored = (ROOT / ".gitignore").read_text().splitlines()
    assert "data/" in ignored
