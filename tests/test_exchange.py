# JSON export and import
import json
from datetime import date

import pytest

from backend.models.user import DailyLog, DailyRecord, Goal, Profile, User, VitalSign
from backend.services import exchange

EXPORT = "/api/exchange/export/json"
IMPORT = "/api/exchange/import/json"


def user_id(session_factory, email):
    db = session_factory()
    try:
        return db.query(User).filter(User.email == email).one().id
    finally:
        db.close()


def add_day(session_factory, uid, day, heart_rate=70, steps=1000, notes=None):
    db = session_factory()
    try:
        db.add(DailyRecord(
            user_id=uid,
            record_date=day,
            vital_sign=VitalSign(user_id=uid, heart_rate=heart_rate, spo2=98),
            daily_log=DailyLog(user_id=uid, steps=steps, notes=notes),
        ))
        db.commit()
    finally:
        db.close()


def count_records(session_factory, uid):
    db = session_factory()
    try:
        return db.query(DailyRecord).filter(DailyRecord.user_id == uid).count()
    finally:
        db.close()


def export(client, headers, grant):
    grant(headers, "export")
    return client.get(EXPORT, headers=headers)


def do_import(client, headers, grant, body, **params):
    grant(headers, "import")
    return client.post(IMPORT, headers=headers, params=params, json=body)


def day_file(*days, **extra):
    return {
        "format": "healthtally-export",
        "version": 1,
        "records": [
            {"record_date": d, "vital_sign": {"heart_rate": 60 + i}, "daily_log": {"steps": 100 * i}}
            for i, d in enumerate(days)
        ],
        **extra,
    }


# --- checks ---------------------------------------------------------------


def test_needs_login(client):
    assert client.get(EXPORT).status_code == 401
    assert client.post(IMPORT, json=day_file()).status_code == 401


def test_needs_the_extra_check(client, logged_in):
    out = client.get(EXPORT, headers=logged_in.headers)
    assert out.status_code == 403
    assert out.json()["detail"]["step_up"] == {"action": "export", "method": "otp"}
    back = client.post(IMPORT, headers=logged_in.headers, json=day_file())
    assert back.status_code == 403
    assert back.json()["detail"]["step_up"]["action"] == "import"


def test_one_check_covers_one_use(client, logged_in, stepup_grant):
    assert export(client, logged_in.headers, stepup_grant).status_code == 200
    assert client.get(EXPORT, headers=logged_in.headers).status_code == 403


def test_export_check_does_not_allow_import(client, logged_in, stepup_grant):
    stepup_grant(logged_in.headers, "export")
    out = client.post(IMPORT, headers=logged_in.headers, json=day_file())
    assert out.status_code == 403


# --- export ------------------------------------------------------------------


def test_export_of_a_new_account_is_empty(client, logged_in, stepup_grant):
    response = export(client, logged_in.headers, stepup_grant)
    assert response.status_code == 200
    body = response.json()
    assert body["format"] == "healthtally-export" and body["version"] == 1
    assert body["records"] == [] and body["profile"] is None and body["goal"] is None
    assert "attachment" in response.headers["content-disposition"]
    assert ".json" in response.headers["content-disposition"]


def test_export_contains_the_data_and_nothing_identifying(
    client, logged_in, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    client.put("/api/profile/me", headers=logged_in.headers,
               json={"email": None, "name": "Maude", "height_cm": 165.5, "gender": "Female",
                     "birthday": "1990-05-17"})
    client.get("/api/goal/me", headers=logged_in.headers)
    add_day(session_factory, uid, date(2025, 3, 2), heart_rate=72, notes="ok")
    add_day(session_factory, uid, date(2025, 3, 1), heart_rate=68)

    response = export(client, logged_in.headers, stepup_grant)
    body = response.json()

    assert [r["record_date"] for r in body["records"]] == ["2025-03-01", "2025-03-02"]
    assert body["records"][1]["vital_sign"]["heart_rate"] == 72
    assert body["records"][1]["daily_log"]["notes"] == "ok"
    assert body["profile"]["name"] == "Maude"
    assert body["profile"]["birthday"] == "1990-05-17"
    assert body["goal"]["goal_text"]

    text = response.text
    assert logged_in.email not in text and str(uid) not in text


# --- import ------------------------------------------------------------------


def test_round_trip_into_another_account(
    client, logged_in, register_user, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    client.put("/api/profile/me", headers=logged_in.headers,
               json={"email": None, "name": "Maude", "weight_kg": 55.0})
    client.get("/api/goal/me", headers=logged_in.headers)
    add_day(session_factory, uid, date(2025, 1, 1), heart_rate=61, notes="a")
    add_day(session_factory, uid, date(2025, 1, 2), heart_rate=62)
    original = export(client, logged_in.headers, stepup_grant).json()

    other_email, tokens = register_user()
    other = {"Authorization": f"Bearer {tokens['access_token']}"}
    result = do_import(client, other, stepup_grant, original, apply_profile=True)
    assert result.status_code == 200
    assert result.json() == {"created": 2, "updated": 0, "skipped": 0,
                             "profile_applied": True, "goal_applied": True}

    copy = export(client, other, stepup_grant).json()
    original.pop("exported_at"); copy.pop("exported_at")
    assert copy == original

    # The first account is untouched
    assert count_records(session_factory, uid) == 2


def test_import_skips_existing_days_by_default(
    client, logged_in, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2025, 5, 1), heart_rate=99)
    result = do_import(client, logged_in.headers, stepup_grant,
                       day_file("2025-05-01", "2025-05-02"))
    assert result.json()["created"] == 1 and result.json()["skipped"] == 1
    kept = export(client, logged_in.headers, stepup_grant).json()["records"]
    assert kept[0]["vital_sign"]["heart_rate"] == 99  # not replaced


def test_import_can_overwrite_existing_days(
    client, logged_in, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2025, 5, 1), heart_rate=99, notes="old note")
    result = do_import(client, logged_in.headers, stepup_grant,
                       day_file("2025-05-01"), on_conflict="overwrite")
    assert result.json()["updated"] == 1
    record = export(client, logged_in.headers, stepup_grant).json()["records"][0]
    assert record["vital_sign"]["heart_rate"] == 60
    assert record["daily_log"]["notes"] is None  # the file wins completely


def test_profile_is_only_applied_when_asked(client, logged_in, stepup_grant):
    body = day_file("2025-06-01", profile={"name": "Imported"}, goal={"goal_text": "Walk"})
    plain = do_import(client, logged_in.headers, stepup_grant, body)
    assert plain.json()["profile_applied"] is False
    me = client.get("/api/profile/me", headers=logged_in.headers).json()
    assert me["profile"]["name"] == "User"

    asked = do_import(client, logged_in.headers, stepup_grant, body, apply_profile=True,
                      on_conflict="overwrite")
    assert asked.json()["profile_applied"] is True
    me = client.get("/api/profile/me", headers=logged_in.headers).json()
    assert me["profile"]["name"] == "Imported"
    assert client.get("/api/goal/me", headers=logged_in.headers).json()["goal_text"] == "Walk"


@pytest.mark.parametrize(
    "body",
    [
        {"format": "something-else", "version": 1, "records": []},
        {"format": "healthtally-export", "version": 2, "records": []},
        {"format": "healthtally-export", "version": 1, "surprise": True},
        {"format": "healthtally-export", "version": 1,
         "records": [{"record_date": "2025-01-01", "vital_sign": {"heart_rate": "fast"}}]},
        {"format": "healthtally-export", "version": 1,
         "records": [{"record_date": "not a date"}]},
        {"format": "healthtally-export", "version": 1,
         "records": [{"record_date": "2025-01-01", "vital_sign": {"made_up": 1}}]},
        {"format": "healthtally-export", "version": 1, "profile": {"name": "x" * 51}},
        {"format": "healthtally-export", "version": 1, "profile": {"gender": "Robot"}},
    ],
)
def test_bad_files_are_rejected_and_write_nothing(
    client, logged_in, stepup_grant, session_factory, body
):
    uid = user_id(session_factory, logged_in.email)
    response = do_import(client, logged_in.headers, stepup_grant, body)
    assert response.status_code == 422
    assert count_records(session_factory, uid) == 0


def test_two_records_for_one_day_are_rejected(
    client, logged_in, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    response = do_import(client, logged_in.headers, stepup_grant,
                         day_file("2025-01-01", "2025-01-01"))
    assert response.status_code == 422
    assert count_records(session_factory, uid) == 0


def test_a_rejected_file_still_uses_up_the_check(client, logged_in, stepup_grant):
    bad = {"format": "nope", "version": 1}
    assert do_import(client, logged_in.headers, stepup_grant, bad).status_code == 422
    # The check is spent, so the corrected file needs a new one
    again = client.post(IMPORT, headers=logged_in.headers, json=day_file("2025-01-01"))
    assert again.status_code == 403


def test_import_is_all_or_nothing(
    client, logged_in, stepup_grant, session_factory, monkeypatch
):
    uid = user_id(session_factory, logged_in.email)
    real = exchange._new_record
    calls = []

    def flaky(user, item):
        calls.append(item.record_date)
        if len(calls) == 3:
            raise RuntimeError("disk exploded")
        return real(user, item)

    monkeypatch.setattr(exchange, "_new_record", flaky)
    with pytest.raises(RuntimeError):
        do_import(client, logged_in.headers, stepup_grant,
                  day_file("2025-02-01", "2025-02-02", "2025-02-03"))
    assert count_records(session_factory, uid) == 0


def test_exported_file_is_valid_json_and_importable_as_is(
    client, logged_in, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2024, 12, 31))
    raw = export(client, logged_in.headers, stepup_grant).content
    parsed = json.loads(raw)
    # Importing it back into the same account just skips every day
    result = do_import(client, logged_in.headers, stepup_grant, parsed)
    assert result.json()["skipped"] == 1 and result.json()["created"] == 0
