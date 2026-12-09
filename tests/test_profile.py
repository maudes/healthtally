# Profile: read, update, change email, delete account
from uuid import uuid4
from backend.db import get_db
from backend.main import app
from backend.models.user import DailyRecord, Goal, Profile, User

PROFILE = "/api/profile/me"
PROTECTED = "/api/goal/me"


def confirm_email_change(client, headers, mail_outbox):
    """Pass the email OTP check that changing the email needs."""
    asked = client.post(
        "/api/stepup/request", headers=headers, json={"action": "change_email"}
    )
    assert asked.status_code == 200
    done = client.post(
        "/api/stepup/verify",
        headers=headers,
        json={"action": "change_email", "otp": mail_outbox.last_otp},
    )
    assert done.status_code == 200


def new_email():
    return f"{uuid4().hex[:10]}@example.com"


def test_profile_requires_login(client):
    assert client.get(PROFILE).status_code == 401
    assert client.put(PROFILE, json={"email": None}).status_code == 401
    assert client.delete(PROFILE).status_code == 401


def test_get_profile_creates_defaults(client, logged_in):
    response = client.get(PROFILE, headers=logged_in.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == logged_in.email
    assert body["is_verified"] is True
    assert body["profile"]["name"] == "User"
    assert body["profile"]["gender"] == "Other"
    # No made-up birthday for a new user
    assert body["profile"]["birthday"] is None
    # Goals and records have their own endpoints
    assert "goals" not in body and "daily_records" not in body


def test_update_profile_fields(client, logged_in):
    response = client.put(
        PROFILE,
        headers=logged_in.headers,
        json={
            "email": None,
            "name": "Maude",
            "height_cm": 165.5,
            "weight_kg": 55.0,
            "gender": "Female",
            "birthday": "1990-05-17",
        },
    )
    assert response.status_code == 200
    assert response.json()["profile"]["name"] == "Maude"

    # The change is stored, not just echoed back
    profile = client.get(PROFILE, headers=logged_in.headers).json()["profile"]
    assert profile["name"] == "Maude"
    assert profile["height_cm"] == 165.5
    assert profile["weight_kg"] == 55.0
    assert profile["gender"] == "Female"
    assert profile["birthday"] == "1990-05-17"


def test_update_profile_rejects_bad_gender(client, logged_in):
    response = client.put(
        PROFILE,
        headers=logged_in.headers,
        json={"email": None, "gender": "Robot"},
    )
    assert response.status_code == 422


def test_change_email_needs_extra_verification(client, logged_in):
    response = client.put(
        PROFILE, headers=logged_in.headers, json={"email": new_email()}
    )
    assert response.status_code == 403
    assert response.json()["detail"]["step_up"] == {
        "action": "change_email",
        "method": "otp",
    }
    # Nothing changed
    me = client.get(PROFILE, headers=logged_in.headers).json()
    assert me["email"] == logged_in.email


def test_change_email_unverifies_and_signs_out(
    client, logged_in, mail_outbox
):
    new = new_email()
    confirm_email_change(client, logged_in.headers, mail_outbox)
    response = client.put(
        PROFILE, headers=logged_in.headers, json={"email": new}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == new
    assert body["is_verified"] is False

    # All tokens were revoked, so the user has to log in again
    after = client.get(PROFILE, headers=logged_in.headers)
    assert after.status_code == 401


def test_change_email_to_taken_address(
    client, logged_in, register_user, mail_outbox
):
    other_email, _ = register_user()
    confirm_email_change(client, logged_in.headers, mail_outbox)
    response = client.put(
        PROFILE, headers=logged_in.headers, json={"email": other_email}
    )
    assert response.status_code == 409

    # The user stays signed in with the old address
    me = client.get(PROFILE, headers=logged_in.headers)
    assert me.status_code == 200
    assert me.json()["email"] == logged_in.email


def test_same_email_keeps_session(client, logged_in):
    response = client.put(
        PROFILE, headers=logged_in.headers, json={"email": logged_in.email}
    )
    assert response.status_code == 200
    assert client.get(PROFILE, headers=logged_in.headers).status_code == 200


def test_delete_account(client, logged_in, mail_outbox):
    response = client.delete(PROFILE, headers=logged_in.headers)
    assert response.status_code == 200
    assert response.json()["success"] is True

    # The deleted account cannot be used again
    after = client.get(PROTECTED, headers=logged_in.headers)
    assert after.status_code == 400
    assert "deleted" in after.json()["detail"]

    # The email cannot register again, or log in
    again = client.post(
        "/api/auth/register-request", json={"email": logged_in.email}
    )
    assert again.status_code == 400
    login = client.post(
        "/api/auth/login-request", json={"email": logged_in.email}
    )
    assert login.status_code == 400
    assert "deleted" in login.json()["detail"]
    assert len(mail_outbox) == 1  # only the original registration mail


def test_delete_account_removes_related_data(client, logged_in):
    headers = logged_in.headers
    client.get(PROFILE, headers=headers)  # creates the profile
    client.get(PROTECTED, headers=headers)  # creates the goal
    client.post(
        "/api/record/today",
        headers=headers,
        json={
            "vital_sign": {
                "systolic_bp": 120,
                "diastolic_bp": 80,
                "heart_rate": 70,
            },
            "daily_log": {"steps": 100},
        },
    )

    db = next(app.dependency_overrides[get_db]())
    try:
        user = db.query(User).filter(User.email == logged_in.email).one()
        for model in (Profile, Goal, DailyRecord):
            assert db.query(model).filter(model.user_id == user.id).count() == 1

        assert client.delete(PROFILE, headers=headers).status_code == 200

        db.expire_all()
        for model in (Profile, Goal, DailyRecord):
            assert db.query(model).filter(model.user_id == user.id).count() == 0
        # The user row stays, marked as deleted
        assert db.query(User).filter(User.id == user.id).one().deleted_at
    finally:
        db.close()


def test_local_owner_placeholder_email_is_readable_and_keepable(client, logged_in, session_factory):
    # A local vault set up without an address stores a .local placeholder,
    # which the email validator rejects. The profile must still load and save.
    from backend.models.user import User
    from backend.schemas.profile import LOCAL_OWNER_EMAIL

    db = session_factory()
    try:
        user = db.query(User).filter(User.email == logged_in.email).one()
        user.email = LOCAL_OWNER_EMAIL
        db.commit()
    finally:
        db.close()

    got = client.get(PROFILE, headers=logged_in.headers)
    assert got.status_code == 200
    assert got.json()["email"] == LOCAL_OWNER_EMAIL

    saved = client.put(
        PROFILE, headers=logged_in.headers,
        json={"email": LOCAL_OWNER_EMAIL, "name": "Maude"},
    )
    assert saved.status_code == 200
    assert saved.json()["profile"]["name"] == "Maude"


def test_update_rejects_a_bad_email(client, logged_in):
    response = client.put(PROFILE, headers=logged_in.headers, json={"email": "not-an-email"})
    assert response.status_code == 422
