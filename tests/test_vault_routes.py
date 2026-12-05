# Passphrase login over HTTP
import json
import os

import pytest

from backend import db as app_db
from backend.config import app_config
from backend.config.app_config import AppConfig, VaultConfig, save_config
from backend.db import get_session_factory
from backend.main import app
from backend.routers.vault import require_localhost
from backend.services import attempt_limit
from backend.services.idle_lock import idle_lock

BASE = "/api/vault"
PASSPHRASE = "correct horse battery"
CHEAP = VaultConfig(time_cost=1, memory_cost_kib=8, parallelism=1)


class Clock:
    now = 5000.0

    def __call__(self):
        return self.now


@pytest.fixture()
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(attempt_limit, "now", clock)
    return clock


@pytest.fixture(autouse=True)
def local_only():
    app.dependency_overrides[require_localhost] = lambda: None
    yield
    app.dependency_overrides.pop(require_localhost, None)


@pytest.fixture(autouse=True)
def cheap_hashing():
    """Start from settings with fast Argon2, so setup stays quick."""
    save_config(AppConfig(vault=CHEAP))
    app_config.reload_config()


@pytest.fixture(autouse=True)
def fresh_idle_clock(monkeypatch):
    monkeypatch.setattr(idle_lock, "clock", Clock())
    idle_lock.last_activity = idle_lock.clock()


@pytest.fixture()
def vault(client):
    """A vault with a passphrase, plus its recovery key."""
    response = client.post(f"{BASE}/setup", json={"passphrase": PASSPHRASE})
    assert response.status_code == 200
    return response.json()["recovery_key"]


def login(client, passphrase=PASSPHRASE):
    return client.post(f"{BASE}/login", json={"passphrase": passphrase})


def headers(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_status_before_setup(client):
    assert client.get(f"{BASE}/status").json() == {
        "passphrase_set": False,
        "locked": False,
        "encrypted": False,
        "email_otp_login": True,
        "passphrase_login": False,
    }


def test_setup_is_localhost_only(client):
    app.dependency_overrides.pop(require_localhost)
    response = client.post(f"{BASE}/setup", json={"passphrase": PASSPHRASE})
    assert response.status_code == 403  # the test client is not 127.0.0.1


def test_setup_saves_settings_without_secrets(client):
    response = client.post(f"{BASE}/setup", json={"passphrase": PASSPHRASE})
    assert response.status_code == 200
    recovery_key = response.json()["recovery_key"]

    assert client.get(f"{BASE}/status").json()["passphrase_set"] is True
    saved = open(os.environ[app_config.PATH_ENV_VAR]).read()
    assert PASSPHRASE not in saved and recovery_key not in saved
    config = json.loads(saved)
    assert config["vault"]["configured"] is True
    assert config["login"]["passphrase"] is True


def test_setup_twice_and_weak_passphrase(client, vault):
    again = client.post(f"{BASE}/setup", json={"passphrase": PASSPHRASE})
    assert again.status_code == 409


def test_weak_passphrase_is_rejected(client):
    response = client.post(f"{BASE}/setup", json={"passphrase": "short"})
    assert response.status_code == 422
    assert client.get(f"{BASE}/status").json()["passphrase_set"] is False


def test_login_before_setup(client):
    assert login(client).status_code == 400


def test_login_gives_working_tokens(client, vault):
    response = login(client)
    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    me = client.get("/api/goal/me", headers=headers(response))
    assert me.status_code == 200


def test_wrong_passphrase_then_backoff(client, vault, clock):
    assert login(client, "not the passphrase").status_code == 401

    # Even the right passphrase waits until the delay is over
    blocked = login(client)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1

    clock.now += 3
    assert login(client).status_code == 200


def test_lock_after_too_many_misses(client, vault, clock):
    for _ in range(5):
        assert login(client, "wrong passphrase!").status_code == 401
        clock.now += 70  # long enough to skip the short delays

    locked = login(client)  # the right one, but the login is locked
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) > 25 * 60

    clock.now += 31 * 60
    assert login(client).status_code == 200


def test_lock_signs_out(client, vault):
    tokens = login(client)
    response = client.post(f"{BASE}/lock", headers=headers(tokens))
    assert response.status_code == 200
    assert client.get("/api/goal/me", headers=headers(tokens)).status_code == 401


def test_change_passphrase(client, vault, clock):
    tokens = login(client)
    auth = headers(tokens)
    new = "a brand new phrase"

    wrong = client.post(
        f"{BASE}/change-passphrase", headers=auth,
        json={"current_passphrase": "nope nope nope", "new_passphrase": new},
    )
    assert wrong.status_code == 401
    clock.now += 5

    weak = client.post(
        f"{BASE}/change-passphrase", headers=auth,
        json={"current_passphrase": PASSPHRASE, "new_passphrase": "tiny"},
    )
    assert weak.status_code == 422

    ok = client.post(
        f"{BASE}/change-passphrase", headers=auth,
        json={"current_passphrase": PASSPHRASE, "new_passphrase": new},
    )
    assert ok.status_code == 200

    assert login(client, PASSPHRASE).status_code == 401
    clock.now += 5
    assert login(client, new).status_code == 200


def test_change_passphrase_needs_login(client, vault):
    response = client.post(
        f"{BASE}/change-passphrase",
        json={"current_passphrase": PASSPHRASE, "new_passphrase": "another one!!"},
    )
    assert response.status_code == 401


def test_recover_with_the_recovery_key(client, vault, clock):
    wrong = client.post(
        f"{BASE}/recover",
        json={"recovery_key": "AAAA-BBBB-CCCC-DDDD", "new_passphrase": "fresh start phrase"},
    )
    assert wrong.status_code == 401
    clock.now += 5

    ok = client.post(
        f"{BASE}/recover",
        json={"recovery_key": vault, "new_passphrase": "fresh start phrase"},
    )
    assert ok.status_code == 200
    assert login(client, PASSPHRASE).status_code == 401
    clock.now += 5
    assert login(client, "fresh start phrase").status_code == 200


def test_idle_lock_signs_out_on_the_next_request(client, vault):
    tokens = login(client)
    auth = headers(tokens)
    assert client.get("/api/goal/me", headers=auth).status_code == 200

    idle_lock.clock.now += 16 * 60  # past the 15 minute default
    after = client.get("/api/goal/me", headers=auth)
    assert after.status_code == 401

    # Logging in again works and restarts the idle clock
    assert login(client).status_code == 200


def test_status_does_not_keep_the_vault_awake(client, vault):
    login(client)
    idle_lock.clock.now += 10 * 60
    client.get(f"{BASE}/status")
    idle_lock.clock.now += 10 * 60  # 20 minutes since the last real request
    assert idle_lock.expired(app_config.get_config())


def test_encrypted_vault_end_to_end(client, tmp_path, monkeypatch, clock):
    pytest.importorskip("sqlcipher3")
    config = AppConfig(vault=CHEAP)
    config.data_storage.path = str(tmp_path / "data" / "vault.db")
    save_config(config)
    app_config.reload_config()

    # Use the real database module, not the shared test database
    monkeypatch.setattr(app_db, "engine", None)
    monkeypatch.setattr(app_db, "SessionLocal", app_db.sessionmaker())
    original_factory = app.dependency_overrides.pop(get_session_factory)
    try:
        response = client.post(
            f"{BASE}/setup", json={"passphrase": PASSPHRASE, "encrypt": True}
        )
        assert response.status_code == 200
        db_file = tmp_path / "data" / "vault.db"
        assert not db_file.read_bytes().startswith(b"SQLite format 3")

        # Locked until the right passphrase arrives
        app_db.lock()
        assert client.get(f"{BASE}/status").json()["locked"] is True
        with pytest.raises(Exception):
            next(app_db.get_db())

        assert login(client, "wrong passphrase!").status_code == 401
        assert app_db.is_locked()
        clock.now += 5

        ok = login(client)
        assert ok.status_code == 200
        assert not app_db.is_locked()
        assert client.get(f"{BASE}/status").json()["locked"] is False

        # The owner account lives in the encrypted database
        session = app_db.SessionLocal()
        try:
            from backend.models.user import User
            assert session.query(User).count() == 1
        finally:
            session.close()
        app_db.lock()
    finally:
        app.dependency_overrides[get_session_factory] = original_factory
