# import sys
# print("PYTHONPATH:", sys.path)
# Shared functions and fixtures for tests
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from backend.models.umixin import Base
from backend.db import get_db, get_session_factory
from fastapi.testclient import TestClient
from backend.main import app
from backend.redis_client import get_redis_client
from backend.models.user import Goal, User
from backend.routers.auth import get_current_user
from uuid import uuid4
from fnmatch import fnmatchcase
from types import SimpleNamespace

# Use SQLite in-memory DB (Rebuild on each test run) & build connection/session
TEST_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    # One shared connection, so the TestClient's thread sees the same
    # in-memory database as the fixtures
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False
)

# Build up test DB (metadata)
Base.metadata.create_all(bind=engine)


# Replace FastAPI `get_db` dependency
def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
app.dependency_overrides[get_session_factory] = lambda: TestingSessionLocal


@pytest.fixture()
def session_factory():
    """Sessions on the shared test database, for tests that touch rows."""
    return TestingSessionLocal


@pytest.fixture()
def client():
    return TestClient(app)

# TsetClient: mimics HTTP requests to FastAPI app


@pytest.fixture()
def auth_client(client):
    """TestClient logged in as a throwaway user.

    Overrides `get_current_user`, so no token or Redis is needed.
    """
    db = TestingSessionLocal()
    user = User(email=f"{uuid4()}@test.com", is_verified=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        db.query(Goal).filter(Goal.user_id == user.id).delete()
        db.delete(user)
        db.commit()
        db.close()


class FakeRedis:
    """In-memory stand-in for the Upstash client.

    Covers the methods the app uses: set, setex, get, delete and scan.
    Expiry is recorded in `ttls` but not enforced.
    """

    def __init__(self):
        self.store = {}
        self.ttls = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value
        self.ttls[key] = ex

    async def setex(self, key, seconds, value):
        self.store[key] = value
        self.ttls[key] = seconds

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)
            self.ttls.pop(key, None)

    async def scan(self, cursor, match="*", count=None):
        return 0, [k for k in list(self.store) if fnmatchcase(k, match)]


class MailOutbox(list):
    """Collects the OTP emails the app would send."""

    fail = False

    @property
    def last_otp(self):
        return self[-1]["otp"]


@pytest.fixture(autouse=True)
def fake_redis():
    """Every test talks to a fresh fake Redis, never the real one."""
    fake = FakeRedis()
    app.dependency_overrides[get_redis_client] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_redis_client, None)


@pytest.fixture(autouse=True)
def mail_outbox(monkeypatch):
    """Replace SMTP, so no test sends a real email."""
    outbox = MailOutbox()

    async def fake_send(subject, recipients, template_name, context):
        if outbox.fail:
            return False, "mock SMTP failure"
        outbox.append({
            "recipients": recipients,
            "otp": context["otp"],
        })
        return True, "Email sent successfully."

    monkeypatch.setattr("backend.routers.auth.send_otp_email", fake_send)
    monkeypatch.setattr("backend.routers.stepup.send_otp_email", fake_send)
    return outbox


@pytest.fixture()
def register_user(client, mail_outbox):
    """Register through the real API; returns (email, token response)."""
    def _register(email=None):
        email = email or f"{uuid4().hex[:10]}@example.com"
        response = client.post(
            "/api/auth/register-request", json={"email": email}
        )
        assert response.status_code == 200, response.text
        verify = client.post(
            "/api/auth/verify",
            params={"mode": "register"},
            json={
                "otp": mail_outbox.last_otp,
                "token": response.json()["token"],
            },
        )
        assert verify.status_code == 200, verify.text
        return email, verify.json()

    return _register


@pytest.fixture()
def logged_in(register_user):
    """A user who went through register and verify, with real tokens."""
    email, tokens = register_user()
    return SimpleNamespace(
        email=email,
        tokens=tokens,
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )


@pytest.fixture(scope="session")
def redis_client():
    client = get_redis_client()
    return client


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Every test starts from default settings, never the real
    data/healthtally.config.json of whoever runs the tests."""
    from backend.config import app_config

    monkeypatch.setenv(
        app_config.PATH_ENV_VAR, str(tmp_path / "settings" / "config.json")
    )
    monkeypatch.setattr(app_config, "_cached", None)


@pytest.fixture()
def stepup_grant(client, mail_outbox):
    """Pass the email OTP check for an action (a single-use grant)."""
    def _grant(headers, action):
        asked = client.post(
            "/api/stepup/request", headers=headers, json={"action": action}
        )
        assert asked.status_code == 200, asked.text
        done = client.post(
            "/api/stepup/verify",
            headers=headers,
            json={"action": action, "otp": mail_outbox.last_otp},
        )
        assert done.status_code == 200, done.text
    return _grant
