# Auth flow: register, login, verify OTP, protected routes, refresh, logout
from uuid import uuid4

PROTECTED = "/api/goal/me"


def new_email():
    return f"{uuid4().hex[:10]}@example.com"


def verify(client, mode, otp, token):
    return client.post(
        "/api/auth/verify",
        params={"mode": mode},
        json={"otp": otp, "token": token},
    )


# ---- register-request ----------------------------------------------------

def test_register_request_sends_otp(client, mail_outbox, fake_redis):
    email = new_email()
    response = client.post("/api/auth/register-request", json={"email": email})

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "register"
    assert body["redirect_to"] == "/verify"
    assert body["token"]

    assert len(mail_outbox) == 1
    assert mail_outbox[0]["recipients"] == [email]
    assert len(mail_outbox.last_otp) == 8
    # The OTP is kept for 30 minutes
    assert fake_redis.store[f"otp:{email}"] == mail_outbox.last_otp
    assert fake_redis.ttls[f"otp:{email}"] == 1800


def test_register_request_rejects_invalid_email(client, mail_outbox):
    response = client.post(
        "/api/auth/register-request", json={"email": "not-an-email"}
    )
    assert response.status_code == 422
    assert mail_outbox == []


def test_register_request_rejects_existing_user(client, register_user):
    email, _ = register_user()
    response = client.post("/api/auth/register-request", json={"email": email})
    assert response.status_code == 400
    assert "already registered" in response.json()["detail"]


def test_register_request_reports_mail_failure(client, mail_outbox):
    mail_outbox.fail = True
    response = client.post(
        "/api/auth/register-request", json={"email": new_email()}
    )
    assert response.status_code == 500
    assert "mock SMTP failure" in response.json()["detail"]


# ---- verify --------------------------------------------------------------

def test_verify_register_returns_tokens(client, mail_outbox):
    response = client.post(
        "/api/auth/register-request", json={"email": new_email()}
    )
    result = verify(
        client, "register", mail_outbox.last_otp, response.json()["token"]
    )
    assert result.status_code == 200
    body = result.json()
    assert body["token_type"] == "bearer"
    assert body["redirect_to"] == "/home"
    assert body["access_token"] and body["refresh_token"]


def test_verify_rejects_wrong_otp(client, mail_outbox):
    response = client.post(
        "/api/auth/register-request", json={"email": new_email()}
    )
    wrong = "00000000" if mail_outbox.last_otp != "00000000" else "11111111"
    result = verify(client, "register", wrong, response.json()["token"])
    assert result.status_code == 400
    assert "Invalid OTP" in result.json()["detail"]


def test_verify_rejects_malformed_otp(client):
    result = verify(client, "register", "12ab", "whatever")
    assert result.status_code == 422


def test_verify_rejects_garbage_token(client):
    result = verify(client, "register", "12345678", "not.a.jwt")
    assert result.status_code == 400
    assert "cannot be verified" in result.json()["detail"]


def test_verify_otp_token_works_only_once(client, mail_outbox):
    response = client.post(
        "/api/auth/register-request", json={"email": new_email()}
    )
    token = response.json()["token"]
    otp = mail_outbox.last_otp

    assert verify(client, "register", otp, token).status_code == 200
    again = verify(client, "register", otp, token)
    assert again.status_code == 401
    assert "revoked" in again.json()["detail"]


def test_verify_rejects_unknown_mode(client):
    result = verify(client, "hacker", "12345678", "x")
    assert result.status_code == 422


# ---- login-request -------------------------------------------------------

def test_login_flow_returns_tokens(client, register_user, mail_outbox):
    email, _ = register_user()

    response = client.post("/api/auth/login-request", json={"email": email})
    assert response.status_code == 200
    assert response.json()["mode"] == "login"
    assert mail_outbox[-1]["recipients"] == [email]

    result = verify(
        client, "login", mail_outbox.last_otp, response.json()["token"]
    )
    assert result.status_code == 200
    assert result.json()["access_token"]


def test_login_request_unknown_user(client, mail_outbox):
    response = client.post(
        "/api/auth/login-request", json={"email": new_email()}
    )
    assert response.status_code == 404
    assert mail_outbox == []


def test_login_request_reports_mail_failure(client, register_user, mail_outbox):
    email, _ = register_user()
    mail_outbox.fail = True
    response = client.post("/api/auth/login-request", json={"email": email})
    assert response.status_code == 500


# ---- using the access token ----------------------------------------------

def test_access_token_unlocks_protected_route(client, logged_in):
    response = client.get(PROTECTED, headers=logged_in.headers)
    assert response.status_code == 200


def test_protected_route_requires_token(client):
    assert client.get(PROTECTED).status_code == 401


def test_protected_route_rejects_garbage_token(client):
    response = client.get(
        PROTECTED, headers={"Authorization": "Bearer not.a.jwt"}
    )
    assert response.status_code == 401


def test_refresh_token_cannot_be_used_as_access_token(client, logged_in):
    headers = {"Authorization": f"Bearer {logged_in.tokens['refresh_token']}"}
    assert client.get(PROTECTED, headers=headers).status_code == 401


# ---- token-refresh -------------------------------------------------------

def test_token_refresh_issues_working_access_token(client, logged_in):
    headers = {"Authorization": f"Bearer {logged_in.tokens['refresh_token']}"}
    response = client.post("/api/auth/token-refresh", headers=headers)
    assert response.status_code == 200

    new_headers = {
        "Authorization": f"Bearer {response.json()['access_token']}"
    }
    assert client.get(PROTECTED, headers=new_headers).status_code == 200


def test_token_refresh_rejects_access_token(client, logged_in):
    response = client.post("/api/auth/token-refresh", headers=logged_in.headers)
    assert response.status_code == 401


def test_token_refresh_requires_token(client):
    assert client.post("/api/auth/token-refresh").status_code == 401


# ---- logout --------------------------------------------------------------

def test_logout_revokes_every_token(client, logged_in):
    response = client.post("/api/auth/logout", headers=logged_in.headers)
    assert response.status_code == 200
    assert response.json()["success"] is True

    # The access token no longer works
    revoked = client.get(PROTECTED, headers=logged_in.headers)
    assert revoked.status_code == 401
    assert "revoked" in revoked.json()["detail"]

    # Neither does the refresh token
    refresh_headers = {
        "Authorization": f"Bearer {logged_in.tokens['refresh_token']}"
    }
    refresh = client.post("/api/auth/token-refresh", headers=refresh_headers)
    assert refresh.status_code == 401


def test_logout_keeps_other_users_signed_in(client, logged_in, register_user):
    _, other_tokens = register_user()
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    client.post("/api/auth/logout", headers=logged_in.headers)

    assert client.get(PROTECTED, headers=other_headers).status_code == 200
