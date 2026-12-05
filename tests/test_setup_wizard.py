# First-run wizard: one-time code, presets, closing after use
import pytest
from sqlalchemy import create_engine, text

from backend import db as app_db
from backend.config import app_config
from backend.config.app_config import AppConfig, VaultConfig, save_config
from backend.db import get_session_factory
from backend.main import app
from backend.models.user import User
from backend.routers.vault import require_localhost
from backend.services import provisioning
from backend.services.setup_gate import SetupGate, setup_gate

APPLY = "/api/setup/apply"
PASSPHRASE = "correct horse battery"
CHEAP = VaultConfig(time_cost=1, memory_cost_kib=8, parallelism=1)


# --- the gate itself ---------------------------------------------------


def test_gate_announces_and_accepts_its_code():
    shown = []
    gate = SetupGate(announce=shown.append)
    assert not gate.is_open
    code = gate.issue()
    assert code in shown[0]
    assert gate.verify(code)
    assert gate.verify(code.lower().replace("-", " "))  # typed loosely


def test_gate_refuses_wrong_codes_and_closed_gate():
    gate = SetupGate(announce=lambda m: None)
    assert gate.verify("AAAA-BBBB-CCCC-DDDD") is False  # nothing issued
    gate.issue()
    assert gate.verify("AAAA-BBBB-CCCC-DDDD") is False
    gate.close()
    assert gate.is_open is False


def test_too_many_guesses_replace_the_code():
    shown = []
    gate = SetupGate(announce=shown.append, max_failures=3)
    first = gate.issue()
    for _ in range(3):
        assert gate.verify("AAAA-BBBB-CCCC-DDDD") is False
    assert len(shown) == 2  # a new code was printed
    assert gate.verify(first) is False  # the old one is dead


# --- the endpoint ------------------------------------------------------


@pytest.fixture(autouse=True)
def gate(monkeypatch):
    monkeypatch.setattr(setup_gate, "_announce", lambda message: None)
    code = setup_gate.issue()
    yield code
    setup_gate.close()


@pytest.fixture(autouse=True)
def local_only():
    app.dependency_overrides[require_localhost] = lambda: None
    yield
    app.dependency_overrides.pop(require_localhost, None)


@pytest.fixture(autouse=True)
def base_config(tmp_path):
    config = AppConfig(vault=CHEAP)
    config.data_storage.path = str(tmp_path / "data" / "app.db")
    save_config(config)
    app_config.reload_config()


@pytest.fixture()
def real_db(monkeypatch):
    """Run against the real database module instead of the shared test one."""
    monkeypatch.setattr(app_db, "engine", None)
    monkeypatch.setattr(app_db, "SessionLocal", app_db.sessionmaker())
    original = app.dependency_overrides.pop(get_session_factory)
    yield
    app.dependency_overrides[get_session_factory] = original
    if app_db.engine is not None:
        app_db.engine.dispose()


def apply(client, code, **body):
    return client.post(APPLY, json=body, headers={"X-Setup-Code": code})


def saved():
    return app_config.reload_config()


def test_status_lists_presets_until_done(client, gate):
    before = client.get("/api/setup/status").json()
    assert before["setup_completed"] is False
    assert [p["id"] for p in before["presets"]] == [
        "local_vault", "cloud", "hybrid", "advanced"
    ]
    assert apply(client, gate, preset="cloud").status_code == 200
    after = client.get("/api/setup/status").json()
    assert after == {"setup_completed": True, "presets": []}


def test_localhost_only(client, gate):
    app.dependency_overrides.pop(require_localhost)
    assert apply(client, gate, preset="cloud").status_code == 403


def test_wrong_or_missing_code_changes_nothing(client, gate):
    assert apply(client, "AAAA-BBBB-CCCC-DDDD", preset="cloud").status_code == 403
    assert client.post(APPLY, json={"preset": "cloud"}).status_code == 403
    assert saved().setup_completed is False


def test_cloud_preset_keeps_phase1_behaviour(client, gate):
    response = apply(client, gate, preset="cloud")
    assert response.status_code == 200
    assert response.json() == {"setup_completed": True, "recovery_key": None}
    config = saved()
    assert config.setup_completed is True
    assert config.token_store == "redis"
    assert config.data_storage.engine == "env"
    assert config.login.email_otp is True and config.login.passphrase is False
    assert config.encryption.enabled is False


def test_wizard_closes_after_use(client, gate):
    assert apply(client, gate, preset="cloud").status_code == 200
    assert setup_gate.is_open is False
    again = apply(client, gate, preset="cloud")
    assert again.status_code == 410  # even with the code that just worked


def test_vault_setup_is_closed_after_the_wizard(client, gate):
    apply(client, gate, preset="cloud")
    other = client.post("/api/vault/setup", json={"passphrase": PASSPHRASE})
    assert other.status_code == 409


def test_passphrase_presets_need_a_good_passphrase(client, gate):
    assert apply(client, gate, preset="hybrid").status_code == 422
    weak = apply(client, gate, preset="hybrid", passphrase="short")
    assert weak.status_code == 422
    assert saved().setup_completed is False
    assert setup_gate.is_open  # a mistake does not burn the code


def test_advanced_needs_options_and_sane_ones(client, gate):
    assert apply(client, gate, preset="advanced").status_code == 422
    nothing = apply(
        client, gate, preset="advanced",
        advanced={"passphrase_login": False, "email_otp_login": False},
    )
    assert nothing.status_code == 422
    encrypted_without_passphrase = apply(
        client, gate, preset="advanced",
        advanced={"passphrase_login": False, "storage": "sqlcipher"},
    )
    assert encrypted_without_passphrase.status_code == 422


def test_advanced_cloud_with_local_tokens(client, gate):
    response = apply(
        client, gate, preset="advanced",
        advanced={"email_otp_login": True, "token_store": "localkv"},
    )
    assert response.status_code == 200
    assert saved().token_store == "localkv"


def test_hybrid_creates_a_migrated_local_database(client, gate, real_db, tmp_path):
    response = apply(
        client, gate, preset="hybrid", passphrase=PASSPHRASE,
        email="me@example.com",
    )
    assert response.status_code == 200
    assert len(response.json()["recovery_key"].split("-")) == 8

    config = saved()
    assert config.login.passphrase and config.login.email_otp
    assert config.email_otp_login_allowed is True
    assert config.data_storage.engine == "sqlite"
    assert config.token_store == "localkv"
    assert config.encryption.enabled is False

    engine = create_engine(f"sqlite:///{tmp_path}/data/app.db")
    with engine.connect() as conn:
        tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master"))}
        email = conn.execute(text('SELECT email FROM "user"')).scalar()
    engine.dispose()
    assert {"user", "vital_sign", "alembic_version"} <= tables
    assert email == "me@example.com"


def test_local_vault_is_encrypted_and_passphrase_only(client, gate, real_db, tmp_path):
    pytest.importorskip("sqlcipher3")
    response = apply(client, gate, preset="local_vault", passphrase=PASSPHRASE)
    assert response.status_code == 200

    config = saved()
    assert config.encryption.enabled is True
    assert config.login.email_otp is False
    assert config.token_store == "localkv"
    raw = (tmp_path / "data" / "app.db").read_bytes()
    assert not raw.startswith(b"SQLite format 3")

    # The recovery key from the wizard really works
    from backend.services import vault
    key = vault.unlock_with_recovery(config.vault, response.json()["recovery_key"])
    assert len(key) == 32
    app_db.lock()


def test_failed_setup_leaves_everything_as_it_was(
    client, gate, real_db, monkeypatch
):
    def boom(engine):
        raise RuntimeError("migration failed")

    monkeypatch.setattr(provisioning, "upgrade_to_head", boom)
    with pytest.raises(RuntimeError):
        apply(client, gate, preset="hybrid", passphrase=PASSPHRASE)

    config = saved()
    assert config.setup_completed is False
    assert config.vault.configured is False
    assert setup_gate.is_open  # the code is still usable for a retry
