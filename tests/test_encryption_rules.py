# With encryption on (or email OTP switched off), an emailed code cannot
# replace the passphrase
import pytest
from pydantic import ValidationError

from backend import db as app_db
from backend.config import app_config
from backend.config.app_config import AppConfig, VaultConfig, save_config
from backend.db import get_session_factory
from backend.main import app
from backend.routers.vault import require_localhost
from backend.services import stepup

AUTH = "/api/auth"
EMAIL = {"email": "someone@example.com"}


def use(**changes):
    config = AppConfig(vault=VaultConfig(time_cost=1, memory_cost_kib=8, parallelism=1))
    for section, values in changes.items():
        for key, value in values.items():
            setattr(getattr(config, section), key, value)
    save_config(config)
    app_config.reload_config()
    return config


def test_encryption_cannot_turn_off_passphrase_login():
    with pytest.raises(ValidationError):
        AppConfig(
            encryption={"enabled": True}, login={"passphrase": False}
        )


def test_email_otp_is_allowed_by_default():
    assert AppConfig().email_otp_login_allowed is True


def test_encrypted_data_never_allows_email_otp_login():
    config = AppConfig(
        encryption={"enabled": True}, login={"passphrase": True, "email_otp": True}
    )
    assert config.email_otp_login_allowed is False


def test_switched_off_email_otp_blocks_every_otp_route(client, mail_outbox):
    use(login={"email_otp": False})
    for path in ("register-request", "login-request"):
        response = client.post(f"{AUTH}/{path}", json=EMAIL)
        assert response.status_code == 403, path
        assert response.json()["detail"]["login_method"] == "passphrase"
    verify = client.post(
        f"{AUTH}/verify",
        params={"mode": "login"},
        json={"otp": "12345678", "token": "x"},
    )
    assert verify.status_code == 403
    assert len(mail_outbox) == 0  # nothing was sent


def test_encrypted_vault_blocks_email_otp_even_if_the_flag_says_on(
    client, mail_outbox
):
    use(
        login={"passphrase": True, "email_otp": True},
        encryption={"enabled": True},
    )
    response = client.post(f"{AUTH}/login-request", json=EMAIL)
    assert response.status_code == 403
    assert len(mail_outbox) == 0


def test_status_tells_the_client_which_login_to_show(client):
    use(login={"passphrase": True, "email_otp": True}, encryption={"enabled": True})
    status = client.get("/api/vault/status").json()
    assert status["email_otp_login"] is False
    assert status["encrypted"] is True


def test_passphrase_tier_never_falls_back_to_otp_when_encrypted():
    config = AppConfig(
        encryption={"enabled": True}, login={"passphrase": True}
    )
    assert config.vault.configured is False
    assert stepup.required_method("change_passphrase", config) == "passphrase"


def test_encrypted_setup_switches_email_otp_off(client, tmp_path, monkeypatch):
    pytest.importorskip("sqlcipher3")
    config = use()
    config.data_storage.path = str(tmp_path / "data" / "vault.db")
    save_config(config)
    app_config.reload_config()

    monkeypatch.setattr(app_db, "engine", None)
    monkeypatch.setattr(app_db, "SessionLocal", app_db.sessionmaker())
    original = app.dependency_overrides.pop(get_session_factory)
    app.dependency_overrides[require_localhost] = lambda: None
    try:
        response = client.post(
            "/api/vault/setup",
            json={"passphrase": "correct horse battery", "encrypt": True},
        )
        assert response.status_code == 200
        saved = app_config.get_config()
        assert saved.encryption.enabled is True
        assert saved.login.email_otp is False
        assert saved.login.passphrase is True

        refused = client.post(f"{AUTH}/login-request", json=EMAIL)
        assert refused.status_code == 403
        app_db.lock()
    finally:
        app.dependency_overrides[get_session_factory] = original
        app.dependency_overrides.pop(require_localhost, None)
