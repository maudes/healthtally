# Token store contract and backend selection
import pytest
from upstash_redis.asyncio import Redis

from backend import redis_client
from backend.config import app_config
from backend.config.app_config import AppConfig
from backend.services.token_store import TokenStore

METHODS = ["set", "setex", "get", "delete", "scan"]


def use_config(monkeypatch, **options):
    monkeypatch.setattr(app_config, "_cached", AppConfig(**options))


def test_fake_redis_follows_the_contract(fake_redis):
    # The fake used by all other tests must stay a faithful stand-in
    assert isinstance(fake_redis, TokenStore)


def test_upstash_client_follows_the_contract():
    # Its methods return awaitables rather than being `async def`
    for name in METHODS:
        assert callable(getattr(Redis, name)), name
    client = Redis(url="https://example.invalid", token="x")
    assert isinstance(client, TokenStore)


def test_default_config_uses_redis(monkeypatch):
    use_config(monkeypatch)
    store = redis_client.get_token_store()
    assert isinstance(store, Redis)
    assert isinstance(redis_client.get_redis_client(), Redis)


def test_localkv_is_not_silently_replaced_by_the_cloud(monkeypatch):
    use_config(monkeypatch, token_store="localkv")
    with pytest.raises(NotImplementedError):
        redis_client.get_token_store()
