# Vault crypto, attempt limits and idle lock (no HTTP)
import json

import pytest

from backend.config.app_config import AppConfig, SecurityConfig, VaultConfig
from backend.services import vault
from backend.services.attempt_limit import AttemptLimiter, TooManyAttempts
from backend.services.idle_lock import IdleLock, revoke_all_sessions

pytestmark = pytest.mark.asyncio

# Cheap Argon2 settings, so tests stay fast
CHEAP = VaultConfig(time_cost=1, memory_cost_kib=8, parallelism=1)
PASSPHRASE = "correct horse battery"


def make():
    return vault.create_vault(PASSPHRASE, CHEAP)


async def test_passphrase_unlocks_and_wrong_one_does_not():
    config, _, data_key = make()
    assert len(data_key) == 32
    assert vault.unlock_with_passphrase(config, PASSPHRASE) == data_key
    with pytest.raises(vault.WrongSecret):
        vault.unlock_with_passphrase(config, "wrong passphrase!")


async def test_recovery_key_unlocks_even_if_typed_loosely():
    config, recovery_key, data_key = make()
    assert vault.unlock_with_recovery(config, recovery_key) == data_key
    loose = " " + recovery_key.lower().replace("-", " ") + " "
    assert vault.unlock_with_recovery(config, loose) == data_key
    with pytest.raises(vault.WrongSecret):
        vault.unlock_with_recovery(config, "AAAA-BBBB-CCCC-DDDD")


async def test_recovery_key_shape():
    _, key, _ = make()
    groups = key.split("-")
    assert len(groups) == 8 and all(len(g) == 4 for g in groups)
    assert vault.new_recovery_key() != vault.new_recovery_key()


async def test_stored_settings_hold_no_plain_secrets():
    config, recovery_key, data_key = make()
    text = json.dumps(config.model_dump())
    assert PASSPHRASE not in text
    assert recovery_key not in text
    assert data_key.hex() not in text


async def test_change_passphrase_keeps_the_data_key():
    config, recovery_key, data_key = make()
    changed = vault.rewrap_passphrase(config, data_key, "a brand new phrase")
    assert changed.salt != config.salt
    assert vault.unlock_with_passphrase(changed, "a brand new phrase") == data_key
    with pytest.raises(vault.WrongSecret):
        vault.unlock_with_passphrase(changed, PASSPHRASE)
    # The recovery key still works after a passphrase change
    assert vault.unlock_with_recovery(changed, recovery_key) == data_key


async def test_weak_passphrase_is_rejected():
    with pytest.raises(vault.WeakPassphrase):
        vault.create_vault("short", CHEAP)
    config, _, key = make()
    with pytest.raises(vault.WeakPassphrase):
        vault.rewrap_passphrase(config, key, "tiny")


async def test_same_text_in_different_unicode_forms_matches():
    composed = "café au lait!"
    decomposed = "café au lait!"
    config, _, key = vault.create_vault(composed, CHEAP)
    assert vault.unlock_with_passphrase(config, decomposed) == key


async def test_unconfigured_vault_cannot_unlock():
    with pytest.raises(vault.WrongSecret):
        vault.unlock_with_passphrase(VaultConfig(), PASSPHRASE)


async def test_each_vault_has_its_own_key():
    assert make()[2] != make()[2]


# --- attempt limits ---------------------------------------------------


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture()
def limiter(fake_redis):
    clock = Clock()
    return AttemptLimiter(
        fake_redis,
        SecurityConfig(passphrase_max_attempts=3, lock_minutes=30),
        clock=clock,
    ), clock


async def test_first_miss_waits_one_second_then_doubles(limiter):
    lim, clock = limiter
    await lim.check()  # fine before any miss

    await lim.failed()
    with pytest.raises(TooManyAttempts) as err:
        await lim.check()
    assert err.value.retry_after <= 2
    clock.now += 2
    await lim.check()

    await lim.failed()  # second miss: 2 seconds
    clock.now += 1
    with pytest.raises(TooManyAttempts):
        await lim.check()
    clock.now += 2
    await lim.check()


async def test_lock_after_max_attempts(limiter):
    lim, clock = limiter
    for _ in range(3):
        await lim.failed()
        clock.now += 5
    with pytest.raises(TooManyAttempts) as err:
        await lim.check()
    assert 29 * 60 < err.value.retry_after <= 30 * 60
    clock.now += 30 * 60 + 1
    await lim.check()  # lock is over


async def test_success_clears_the_count(limiter):
    lim, clock = limiter
    await lim.failed()
    clock.now += 5
    await lim.succeeded()
    await lim.check()
    # The count restarted: two more misses are still below the limit of 3
    await lim.failed()
    clock.now += 5
    await lim.failed()
    clock.now += 5
    await lim.check()


# --- idle lock ---------------------------------------------------------


def config_with_vault(minutes=15):
    config = AppConfig()
    config.vault.configured = True
    config.security.idle_lock_minutes = minutes
    return config


async def test_idle_lock_expires_only_after_the_limit():
    clock = Clock()
    idle = IdleLock(clock=clock)
    config = config_with_vault(15)
    clock.now += 14 * 60
    assert not idle.expired(config)
    clock.now += 2 * 60
    assert idle.expired(config)
    idle.touch()
    assert not idle.expired(config)


async def test_idle_lock_is_off_without_vault_or_when_zero():
    clock = Clock()
    idle = IdleLock(clock=clock)
    clock.now += 10_000
    assert not idle.expired(AppConfig())
    assert not idle.expired(config_with_vault(0))


async def test_idle_check_signs_everyone_out(fake_redis, monkeypatch):
    from backend.services import idle_lock as module

    locked = []
    monkeypatch.setattr(module.app_db, "lock", lambda: locked.append(1))
    monkeypatch.setattr(module.app_db, "is_locked", lambda: False)

    await fake_redis.setex("jti:access:u1:a", 100, "valid")
    await fake_redis.setex("jti:refresh:u1:b", 100, "valid")
    await fake_redis.set("otp:u1", "123456")

    clock = Clock()
    idle = IdleLock(clock=clock)
    config = config_with_vault(1)
    config.encryption.enabled = True

    assert await idle.check(config, lambda: fake_redis) is False
    clock.now += 61
    assert await idle.check(config, lambda: fake_redis) is True

    assert await fake_redis.get("jti:access:u1:a") is None
    assert await fake_redis.get("jti:refresh:u1:b") is None
    assert await fake_redis.get("otp:u1") == "123456"  # not a session
    assert locked == [1]


async def test_revoke_all_sessions_on_empty_store(fake_redis):
    await revoke_all_sessions(fake_redis)
