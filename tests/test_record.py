# Daily record: one record per user per day (get, create, update, delete)
RECORD = "/api/record/today"

VITALS = {
    "systolic_bp": 120,
    "diastolic_bp": 80,
    "heart_rate": 68,
    "temperature_celsius": 36.6,
    "spo2": 98,
}
LOG = {"steps": 5000, "medication": True, "mood_rate": 4, "notes": "ok"}


def create(client, headers, vital_sign=None, daily_log=None):
    return client.post(
        RECORD,
        headers=headers,
        json={
            "vital_sign": VITALS if vital_sign is None else vital_sign,
            "daily_log": LOG if daily_log is None else daily_log,
        },
    )


def test_record_requires_login(client):
    assert client.get(RECORD).status_code == 401
    assert client.post(RECORD, json={}).status_code == 401
    assert client.put(RECORD, json={}).status_code == 401
    assert client.delete(RECORD).status_code == 401


def test_get_without_record_returns_empty_form(client, logged_in):
    response = client.get(RECORD, headers=logged_in.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["vital_sign"]["heart_rate"] is None
    assert body["daily_log"]["steps"] is None
    assert body["daily_log"]["medication"] is False
    assert "id" not in body


def test_create_then_get(client, logged_in):
    response = create(client, logged_in.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["vital_sign"]["systolic_bp"] == 120
    assert body["vital_sign"]["temperature_celsius"] == 36.6
    assert body["daily_log"]["steps"] == 5000
    assert body["daily_log"]["medication"] is True

    fetched = client.get(RECORD, headers=logged_in.headers).json()
    assert fetched["id"] == body["id"]
    assert fetched["vital_sign"]["spo2"] == 98


def test_create_twice_is_rejected(client, logged_in):
    assert create(client, logged_in.headers).status_code == 200
    again = create(client, logged_in.headers)
    assert again.status_code == 400
    assert "already submitted" in again.json()["detail"]


def test_create_with_only_some_measurements(client, logged_in):
    # A day may record just a few values; the rest stay empty
    response = create(
        client,
        logged_in.headers,
        vital_sign={"spo2": 97},
        daily_log={"steps": 3000},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["vital_sign"]["spo2"] == 97
    assert body["vital_sign"]["heart_rate"] is None
    assert body["vital_sign"]["systolic_bp"] is None


def test_create_with_no_vital_signs(client, logged_in):
    response = create(client, logged_in.headers, vital_sign={})
    assert response.status_code == 200
    assert response.json()["vital_sign"]["heart_rate"] is None


def test_create_rejects_wrong_types(client, logged_in):
    response = create(
        client, logged_in.headers, vital_sign={"heart_rate": "fast"}
    )
    assert response.status_code == 422


def test_update_changes_only_sent_fields(client, logged_in):
    create(client, logged_in.headers)

    response = client.put(
        RECORD,
        headers=logged_in.headers,
        json={"vital_sign": {"heart_rate": 90}, "daily_log": {"steps": 8000}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["vital_sign"]["heart_rate"] == 90
    assert body["daily_log"]["steps"] == 8000
    # Fields that were not sent keep their value
    assert body["vital_sign"]["systolic_bp"] == 120
    assert body["daily_log"]["mood_rate"] == 4


def test_update_without_record(client, logged_in):
    response = client.put(
        RECORD, headers=logged_in.headers, json={"vital_sign": {"spo2": 97}}
    )
    assert response.status_code == 400
    assert "No record" in response.json()["detail"]


def test_delete_returns_empty_form(client, logged_in):
    create(client, logged_in.headers)

    response = client.delete(RECORD, headers=logged_in.headers)
    assert response.status_code == 200
    assert response.json()["vital_sign"]["heart_rate"] is None

    again = client.get(RECORD, headers=logged_in.headers).json()
    assert "id" not in again

    # A new record can be created after deleting
    assert create(client, logged_in.headers).status_code == 200


def test_delete_without_record(client, logged_in):
    response = client.delete(RECORD, headers=logged_in.headers)
    assert response.status_code == 400


def test_records_are_private_per_user(client, logged_in, register_user):
    create(client, logged_in.headers)

    _, other_tokens = register_user()
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    other = client.get(RECORD, headers=other_headers).json()
    assert "id" not in other  # the other user sees an empty form

    # And the other user can still create their own record for today
    assert create(client, other_headers).status_code == 200
