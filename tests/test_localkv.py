# LocalKV: same behaviour the token and OTP code expects from Redis
import os
import stat

import pytest

from backend.services.localkv import LocalKV
from backend.services.token_store import TokenStore
from backend.services import jwt_token
from fastapi import HTTPException

pytestmark = pytest.mark.asyncio


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture()
def clock():
    return Clock()


@pytest.fixture()
def kv(tmp_path, clock):
    return LocalKV(tmp_path / "data" / "kv.db", clock=clock)


def test_follows_the_token_store_contract(kv):
    assert isinstance(kv, TokenStore)


async def test_set_get_delete(kv):
    assert await kv.get("a") is None
    await kv.set("a", "1")
    assert await kv.get("a") == "1"
    await kv.set("a", "2")  # overwrite
    assert await kv.get("a") == "2"
    assert await kv.delete("a", "missing") == 1
    assert await kv.get("a") is None


async def test_values_expire(kv, clock):
    await kv.setex("short", 10, "x")
    await kv.set("viaset", "y", ex=60)
    await kv.set("forever", "z")

    clock.now += 11
    assert await kv.get("short") is None
    assert await kv.get("viaset") == "y"

    clock.now += 100
    assert await kv.get("viaset") is None
    assert await kv.get("forever") == "z"


async def test_overwrite_without_expiry_clears_old_expiry(kv, clock):
    await kv.setex("k", 10, "old")
    await kv.set("k", "new")  # like Redis SET: drops the TTL
    clock.now += 100
    assert await kv.get("k") == "new"


async def test_scan_matches_glob_and_skips_expired(kv, clock):
    await kv.setex("jti:access:u1:a", 100, "valid")
    await kv.setex("jti:refresh:u1:b", 10, "valid")
    await kv.setex("jti:access:u2:c", 100, "valid")
    await kv.set("otp:u1", "123456")

    cursor, keys = await kv.scan(0, match="jti:*:u1:*")
    assert cursor == 0
    assert sorted(keys) == ["jti:access:u1:a", "jti:refresh:u1:b"]

    clock.now += 11
    _, keys = await kv.scan(0, match="jti:*:u1:*")
    assert keys == ["jti:access:u1:a"]

    _, everything = await kv.scan(0)
    assert len(everything) == 3


async def test_scan_is_case_sensitive(kv):
    await kv.set("Key", "1")
    assert (await kv.scan(0, match="key"))[1] == []


async def test_data_survives_reopening(tmp_path, clock):
    path = tmp_path / "kv.db"
    await LocalKV(path, clock=clock).set("a", "1")
    assert await LocalKV(path, clock=clock).get("a") == "1"


def test_file_is_private(kv):
    assert stat.S_IMODE(os.stat(kv.path).st_mode) == 0o600


async def test_expired_rows_are_cleaned_up(kv, clock):
    await kv.setex("old", 1, "x")
    clock.now += 5
    await kv.set("new", "y")  # any write triggers the cleanup
    conn = kv._connect()
    try:
        rows = conn.execute("SELECT key FROM kv").fetchall()
    finally:
        conn.close()
    assert rows == [("new",)]


async def test_token_flow_works_on_localkv(kv):
    # The real token code, with LocalKV in place of Redis
    payload = {"sub": "user-1", "email": "a@example.com"}
    token = await jwt_token.create_access_token(kv, payload)
    decoded = jwt_token.decode_token(token)
    ok = await jwt_token.validate_token(kv, decoded, "access", True)
    assert ok == {"success": True}

    await jwt_token.revoke_all_tokens(kv, token)
    with pytest.raises(HTTPException) as err:
        await jwt_token.validate_token(kv, decoded, "access", True)
    assert err.value.status_code == 401
