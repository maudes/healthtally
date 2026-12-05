# Settings API: owner only, each change behind its own check
from datetime import datetime, timezone

import pytest

from backend import redis_client
from backend.config import app_config
from backend.config.app_config import AppConfig, VaultConfig, save_config
from backend.models.user import User
from backend.services import vault as vault_service

BASE = "/api/settings"
PASSPHRASE = "correct horse battery"
CHEAP = VaultConfig(time_cost=1, memory_cost_kib=8, parallelism=1)


@pytest.fixture(autouse=True)
def cheap_hashing():
    save_config(AppConfig(vault=CHEAP))
    app_config.reload_config()


@pytest.fixture()
def owner(client, logged_in, session_factory):
    """logged_in, made the owner: every older account is switched off."""
    db = session_factory()
    try:
        db.query(User).filter(User.email != logged_in.email).update(
            {User.deleted_at: datetime.now(timezone.utc)}
        )
        db.commit()
    finally:
        db.close()
    return logged_in


def otp_grant(client, headers, mail_outbox, action):
    assert client.post(
        "/api/stepup/request", headers=headers, json={"action": action}
    ).status_code == 200
    assert client.post(
        "/api/stepup/verify", headers=headers,
        json={"action": action, "otp": mail_outbox.last_otp},
    ).status_code == 200


def passphrase_grant(client, headers, action):
    done = client.post(
        "/api/stepup/verify", headers=headers,
        json={"action": action, "passphrase": PASSPHRASE},
    )
    assert done.status_code == 200, done.text


def post(client, headers, path, **body):
    return client.post(f"{BASE}/{path}", headers=headers, json=body)


def saved():
    return app_config.reload_config()


# --- who may use it ------------------------------------------------------


def test_requires_login(client):
    assert client.get(f"{BASE}/").status_code == 401
    assert client.post(f"{BASE}/token-store", json={"token_store": "localkv"}).status_code == 401


def test_only_the_owner(client, owner, register_user):
    _, tokens = register_user()  # a newer account
    other = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.get(f"{BASE}/", headers=other).status_code == 403
    assert post(client, other, "token-store", token_store="localkv").status_code == 403
    assert saved().token_store == "redis"
    assert client.get(f"{BASE}/", headers=owner.headers).status_code == 200


def test_overview(client, owner):
    body = client.get(f"{BASE}/", headers=owner.headers).json()
    assert body["email"] == owner.email
    assert body["login"] == {"passphrase": False, "email_otp": True}
    assert body["token_store"] == "redis"
    assert body["data_storage"] == "env"
    assert body["encrypted"] is False and body["passphrase_set"] is False
    assert body["verification"]["export"] == "otp"
    assert body["verification"]["switch_token_store"] == "session"
    assert body["verification"]["change_login_methods"] == "otp"  # no passphrase yet


# --- token store ---------------------------------------------------------


def test_switch_to_localkv(client, owner, tmp_path, monkeypatch):
    monkeypatch.setattr(redis_client, "ROOT", tmp_path)
    monkeypatch.setattr(redis_client, "_localkv", None)
    response = post(client, owner.headers, "token-store", token_store="localkv")
    assert response.status_code == 200
    assert response.json() == {"token_store": "localkv", "sign_in_again": True}
    assert saved().token_store == "localkv"
    assert (tmp_path / "data" / "localkv.db").exists()


def test_switch_back_to_redis(client, owner, fake_redis, monkeypatch):
    save_config(AppConfig(vault=CHEAP, token_store="localkv"))
    app_config.reload_config()
    monkeypatch.setattr(redis_client, "_upstash", lambda: fake_redis)
    assert post(client, owner.headers, "token-store", token_store="redis").status_code == 200
    assert saved().token_store == "redis"


def test_same_token_store_is_refused(client, owner):
    assert post(client, owner.headers, "token-store", token_store="redis").status_code == 409


def test_unreachable_token_store_is_not_saved(client, owner, monkeypatch):
    class Broken:
        async def set(self, *args, **kwargs):
            raise ConnectionError("no route")

    monkeypatch.setattr(redis_client, "_local", lambda: Broken())
    response = post(client, owner.headers, "token-store", token_store="localkv")
    assert response.status_code == 400
    assert "ConnectionError" in response.json()["detail"]
    assert saved().token_store == "redis"


def test_unknown_token_store(client, owner):
    assert post(client, owner.headers, "token-store", token_store="floppy").status_code == 422


# --- login methods and passphrase ------------------------------------------


def test_login_methods_need_a_check(client, owner):
    response = post(
        client, owner.headers, "login-methods",
        passphrase_login=False, email_otp_login=True,
    )
    assert response.status_code == 403
    assert response.json()["detail"]["step_up"]["action"] == "change_login_methods"


def test_cannot_enable_passphrase_login_without_a_passphrase(
    client, owner, mail_outbox
):
    otp_grant(client, owner.headers, mail_outbox, "change_login_methods")
    response = post(
        client, owner.headers, "login-methods",
        passphrase_login=True, email_otp_login=True,
    )
    assert response.status_code == 409


def test_must_keep_one_login(client, owner, mail_outbox):
    otp_grant(client, owner.headers, mail_outbox, "change_login_methods")
    response = post(
        client, owner.headers, "login-methods",
        passphrase_login=False, email_otp_login=False,
    )
    assert response.status_code == 422


def test_first_passphrase_then_login_with_it(client, owner, mail_outbox):
    otp_grant(client, owner.headers, mail_outbox, "change_login_methods")
    response = post(client, owner.headers, "passphrase", passphrase=PASSPHRASE)
    assert response.status_code == 200
    assert len(response.json()["recovery_key"].split("-")) == 8
    assert saved().login.passphrase is True
    assert saved().vault.configured is True

    login = client.post("/api/vault/login", json={"passphrase": PASSPHRASE})
    assert login.status_code == 200


def test_first_passphrase_must_be_strong_and_only_once(client, owner, mail_outbox):
    otp_grant(client, owner.headers, mail_outbox, "change_login_methods")
    assert post(client, owner.headers, "passphrase", passphrase="short").status_code == 422
    assert saved().vault.configured is False

    otp_grant(client, owner.headers, mail_outbox, "change_login_methods")
    assert post(client, owner.headers, "passphrase", passphrase=PASSPHRASE).status_code == 200

    # Now the passphrase is the check, and a second first-passphrase is refused
    passphrase_grant(client, owner.headers, "change_login_methods")
    again = post(client, owner.headers, "passphrase", passphrase=PASSPHRASE)
    assert again.status_code == 409


def test_after_a_passphrase_exists_it_is_the_check(client, owner, mail_outbox):
    otp_grant(client, owner.headers, mail_outbox, "change_login_methods")
    post(client, owner.headers, "passphrase", passphrase=PASSPHRASE)

    asked = client.post(
        "/api/stepup/request", headers=owner.headers,
        json={"action": "change_login_methods"},
    )
    assert asked.json() == {"method": "passphrase"}

    passphrase_grant(client, owner.headers, "change_login_methods")
    response = post(
        client, owner.headers, "login-methods",
        passphrase_login=True, email_otp_login=False,
    )
    assert response.status_code == 200
    assert saved().login.email_otp is False
    assert saved().login.passphrase is True


def test_encrypted_data_keeps_passphrase_only(client, owner):
    config = AppConfig(
        vault=CHEAP, login={"passphrase": True, "email_otp": False},
        encryption={"enabled": True},
    )
    config.vault, _, _ = vault_service.create_vault(PASSPHRASE, CHEAP)
    save_config(config)
    app_config.reload_config()

    passphrase_grant(client, owner.headers, "change_login_methods")
    turn_on_otp = post(
        client, owner.headers, "login-methods",
        passphrase_login=True, email_otp_login=True,
    )
    assert turn_on_otp.status_code == 422

    passphrase_grant(client, owner.headers, "change_login_methods")
    turn_off_passphrase = post(
        client, owner.headers, "login-methods",
        passphrase_login=False, email_otp_login=True,
    )
    assert turn_off_passphrase.status_code == 422
    assert saved().login.passphrase is True
