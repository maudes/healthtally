# Step-up verification: tiers, email OTP, passphrase, single-use grants
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.config import app_config
from backend.config.app_config import AppConfig, VaultConfig, save_config
from backend.db import get_db
from backend.main import app
from backend.redis_client import get_redis_client
from backend.routers.stepup import require_stepup
from backend.services import attempt_limit, stepup

BASE = "/api/stepup"
PASSPHRASE = "correct horse battery"
CHEAP = VaultConfig(time_cost=1, memory_cost_kib=8, parallelism=1)


def ask(client, headers, action):
    return client.post(f"{BASE}/request", headers=headers, json={"action": action})


def answer(client, headers, action, **proof):
    return client.post(
        f"{BASE}/verify", headers=headers, json={"action": action, **proof}
    )


def wrong(real):
    return "00000000" if real != "00000000" else "11111111"


def test_requires_login(client):
    assert client.post(f"{BASE}/request", json={"action": "export"}).status_code == 401
    assert client.post(f"{BASE}/verify", json={"action": "export"}).status_code == 401


def test_unknown_action(client, logged_in):
    assert ask(client, logged_in.headers, "launch-rocket").status_code == 422


def test_tiers_follow_the_readme():
    config = AppConfig()
    for action in ("export", "import", "switch_data_storage", "change_email"):
        assert stepup.required_method(action, config) == "otp"
    assert stepup.required_method("switch_token_store", config) == "session"
    # No passphrase yet: the passphrase tier falls back to email OTP
    assert stepup.required_method("change_passphrase", config) == "otp"
    config.vault.configured = True
    assert stepup.required_method("change_passphrase", config) == "passphrase"
    assert stepup.required_method("change_login_methods", config) == "passphrase"


def test_otp_request_sends_mail_to_the_user(client, logged_in, mail_outbox):
    before = len(mail_outbox)
    response = ask(client, logged_in.headers, "export")
    assert response.json() == {"method": "otp", "expires_in": 300}
    assert len(mail_outbox) == before + 1
    assert mail_outbox[-1]["recipients"] == [logged_in.email]


def test_otp_flow_grants_once(client, logged_in, mail_outbox, fake_redis):
    ask(client, logged_in.headers, "export")
    done = answer(client, logged_in.headers, "export", otp=mail_outbox.last_otp)
    assert done.status_code == 200
    assert done.json()["granted"] is True

    # The OTP is spent
    again = answer(client, logged_in.headers, "export", otp=mail_outbox.last_otp)
    assert again.status_code == 400


def test_wrong_otp_is_refused_and_locks_after_three(
    client, logged_in, mail_outbox, monkeypatch
):
    monkeypatch.setattr(attempt_limit, "now", lambda: 1000.0)
    ask(client, logged_in.headers, "export")
    bad = wrong(mail_outbox.last_otp)

    assert answer(client, logged_in.headers, "export", otp=bad).status_code == 400
    assert answer(client, logged_in.headers, "export", otp=bad).status_code == 400
    locked = answer(client, logged_in.headers, "export", otp=bad)
    assert locked.status_code == 429

    # Locked: even the right code and a new request are refused
    assert ask(client, logged_in.headers, "export").status_code == 429


def test_otp_for_one_action_does_not_grant_another(
    client, logged_in, mail_outbox
):
    ask(client, logged_in.headers, "export")
    answer(client, logged_in.headers, "export", otp=mail_outbox.last_otp)
    # The grant is for "export" only
    other = answer(client, logged_in.headers, "import", otp=mail_outbox.last_otp)
    assert other.status_code == 400


def test_malformed_otp_is_rejected(client, logged_in):
    response = answer(client, logged_in.headers, "export", otp="12ab")
    assert response.status_code == 422


def test_session_tier_needs_nothing(client, logged_in):
    assert ask(client, logged_in.headers, "switch_token_store").json() == {
        "method": "session"
    }
    assert answer(client, logged_in.headers, "switch_token_store").json()[
        "granted"
    ] is True


# --- the protecting dependency ---------------------------------------


@pytest.fixture()
def protected_client():
    """A tiny app whose only route needs a step-up for "export"."""
    mini = FastAPI()

    @mini.post("/export")
    async def export(user=Depends(require_stepup("export"))):
        return {"exported": True}

    @mini.post("/token-store")
    async def token_store(user=Depends(require_stepup("switch_token_store"))):
        return {"switched": True}

    mini.dependency_overrides.update(app.dependency_overrides)
    return TestClient(mini)


def test_protected_route_needs_a_grant(
    client, protected_client, logged_in, mail_outbox
):
    blocked = protected_client.post("/export", headers=logged_in.headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["step_up"]["method"] == "otp"

    ask(client, logged_in.headers, "export")
    answer(client, logged_in.headers, "export", otp=mail_outbox.last_otp)

    assert protected_client.post("/export", headers=logged_in.headers).status_code == 200
    # One verification covers one use
    assert protected_client.post("/export", headers=logged_in.headers).status_code == 403


def test_grant_belongs_to_one_user(
    client, protected_client, logged_in, register_user, mail_outbox
):
    ask(client, logged_in.headers, "export")
    answer(client, logged_in.headers, "export", otp=mail_outbox.last_otp)

    _, tokens = register_user()
    other = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert protected_client.post("/export", headers=other).status_code == 403
    assert protected_client.post("/export", headers=logged_in.headers).status_code == 200


def test_grant_expires(client, protected_client, logged_in, mail_outbox, fake_redis):
    ask(client, logged_in.headers, "export")
    answer(client, logged_in.headers, "export", otp=mail_outbox.last_otp)
    assert fake_redis.ttls[
        next(k for k in fake_redis.store if k.startswith("stepup:grant:"))
    ] == 300
    # Expiry itself is the store's job; simulate it
    for key in [k for k in fake_redis.store if k.startswith("stepup:grant:")]:
        del fake_redis.store[key]
    assert protected_client.post("/export", headers=logged_in.headers).status_code == 403


def test_session_tier_route_passes_without_grant(protected_client, logged_in):
    response = protected_client.post("/token-store", headers=logged_in.headers)
    assert response.status_code == 200


# --- passphrase tier --------------------------------------------------


@pytest.fixture()
def with_passphrase():
    from backend.services import vault

    config = AppConfig(vault=CHEAP)
    config.vault, _, _ = vault.create_vault(PASSPHRASE, CHEAP)
    save_config(config)
    app_config.reload_config()


def test_passphrase_tier_asks_for_the_passphrase(
    client, logged_in, with_passphrase, monkeypatch
):
    monkeypatch.setattr(attempt_limit, "now", lambda: 1000.0)
    assert ask(client, logged_in.headers, "change_passphrase").json() == {
        "method": "passphrase"
    }
    bad = answer(client, logged_in.headers, "change_passphrase", passphrase="not it at all")
    assert bad.status_code == 401

    # The miss costs a short delay, like on the login
    wait = answer(client, logged_in.headers, "change_passphrase", passphrase=PASSPHRASE)
    assert wait.status_code == 429

    monkeypatch.setattr(attempt_limit, "now", lambda: 1005.0)
    ok = answer(client, logged_in.headers, "change_passphrase", passphrase=PASSPHRASE)
    assert ok.status_code == 200
    assert ok.json()["method"] == "passphrase"


def test_passphrase_is_required_in_the_body(client, logged_in, with_passphrase):
    response = answer(client, logged_in.headers, "change_passphrase")
    assert response.status_code == 422


def test_otp_cannot_stand_in_once_a_passphrase_exists(
    client, logged_in, with_passphrase, mail_outbox
):
    response = answer(
        client, logged_in.headers, "change_passphrase", otp="12345678"
    )
    assert response.status_code == 422  # needs the passphrase, not an OTP


def test_passphrase_vault_without_email_login_uses_passphrase_for_otp_actions():
    from backend.config.app_config import AppConfig
    from backend.services import stepup

    config = AppConfig()
    config.vault.configured = True
    config.login.passphrase = True
    config.login.email_otp = False
    for action in ("export", "import", "switch_data_storage", "change_email"):
        assert stepup.required_method(action, config) == "passphrase"

    config.login.email_otp = True  # email login still on: email code stays
    assert stepup.required_method("export", config) == "otp"
