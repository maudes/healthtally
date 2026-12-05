# FHIR R4 Bundle export and import of vital signs
from datetime import date

import pytest
from fhir.resources.R4B.bundle import Bundle

from backend.models.user import DailyLog, DailyRecord, User, VitalSign
from backend.services import fhir, fhir_codes as codes

EXPORT = "/api/exchange/export/fhir"
IMPORT = "/api/exchange/import/fhir"
JSON_EXPORT = "/api/exchange/export/json"
LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"


def user_id(session_factory, email):
    db = session_factory()
    try:
        return db.query(User).filter(User.email == email).one().id
    finally:
        db.close()


def add_day(session_factory, uid, day, steps=None, **vitals):
    db = session_factory()
    try:
        db.add(DailyRecord(
            user_id=uid, record_date=day,
            vital_sign=VitalSign(user_id=uid, **vitals),
            daily_log=DailyLog(user_id=uid, steps=steps),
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


def export(client, headers, grant, path=EXPORT):
    grant(headers, "export")
    return client.get(path, headers=headers)


def do_import(client, headers, grant, body, **params):
    grant(headers, "import")
    return client.post(IMPORT, headers=headers, params=params, json=body)


def observations(bundle):
    return [e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation"]


def by_code(bundle, code):
    return [o for o in observations(bundle) if o["code"]["coding"][0]["code"] == code]


def obs(code, value, unit_code, day="2025-02-01", status="final", system=UCUM, **extra):
    return {
        "resourceType": "Observation", "status": status,
        "code": {"coding": [{"system": LOINC, "code": code}]},
        "effectiveDateTime": day,
        "valueQuantity": {"value": value, "system": system, "code": unit_code, "unit": unit_code},
        **extra,
    }


def bundle_of(*resources):
    return {
        "resourceType": "Bundle", "type": "collection",
        "entry": [{"resource": r} for r in resources],
    }


def vitals_of(client, headers, grant):
    records = export(client, headers, grant, JSON_EXPORT).json()["records"]
    return {r["record_date"]: r["vital_sign"] for r in records}


# --- the code table ------------------------------------------------------


def test_code_table_matches_the_checked_sources():
    expected = {
        "systolic_bp": ("8480-6", "mm[Hg]"),
        "diastolic_bp": ("8462-4", "mm[Hg]"),
        "heart_rate": ("8867-4", "/min"),
        "temperature_celsius": ("8310-5", "Cel"),
        "spo2": ("59408-5", "%"),
        "pre_glucose": ("88365-2", "mg/dL"),
        "post_glucose": ("87422-2", "mg/dL"),
    }
    table = {m.field: (m.code, m.ucum) for m in [codes.SYSTOLIC, codes.DIASTOLIC, *codes.SINGLE]}
    assert table == expected
    assert codes.BP_PANEL_CODE == "85354-9"
    assert codes.BY_CODE["2708-6"] is codes.SPO2  # accepted on import


# --- access ----------------------------------------------------------------


def test_needs_login_and_the_extra_check(client, logged_in, stepup_grant):
    assert client.get(EXPORT).status_code == 401
    assert client.post(IMPORT, json=bundle_of()).status_code == 401
    assert client.get(EXPORT, headers=logged_in.headers).status_code == 403
    assert client.post(IMPORT, headers=logged_in.headers, json=bundle_of()).status_code == 403
    stepup_grant(logged_in.headers, "export")
    wrong = client.post(IMPORT, headers=logged_in.headers, json=bundle_of())
    assert wrong.status_code == 403  # an export check is not an import check


# --- export ------------------------------------------------------------------


def test_export_of_a_new_account_is_a_valid_empty_bundle(client, logged_in, stepup_grant):
    response = export(client, logged_in.headers, stepup_grant)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/fhir+json")
    assert "attachment" in response.headers["content-disposition"]
    body = response.json()
    assert body["resourceType"] == "Bundle" and body["type"] == "collection"
    assert observations(body) == []
    Bundle.model_validate(body)


def test_export_maps_every_measurement(client, logged_in, stepup_grant, session_factory):
    uid = user_id(session_factory, logged_in.email)
    client.put("/api/profile/me", headers=logged_in.headers,
               json={"email": None, "name": "Maude", "gender": "Female", "birthday": "1990-05-17"})
    add_day(session_factory, uid, date(2025, 3, 1),
            systolic_bp=120, diastolic_bp=80, heart_rate=68, temperature_celsius=36.6,
            spo2=98, pre_glucose=95, post_glucose=130)

    response = export(client, logged_in.headers, stepup_grant)
    body = response.json()
    Bundle.model_validate(body)  # structurally valid FHIR

    patient = next(e["resource"] for e in body["entry"] if e["resource"]["resourceType"] == "Patient")
    assert patient["gender"] == "female" and patient["birthDate"] == "1990-05-17"
    assert "name" not in patient
    assert logged_in.email not in response.text and str(uid) not in response.text
    assert "Maude" not in response.text

    bp = by_code(body, "85354-9")[0]
    parts = {c["code"]["coding"][0]["code"]: c["valueQuantity"] for c in bp["component"]}
    assert parts["8480-6"]["value"] == 120 and parts["8480-6"]["code"] == "mm[Hg]"
    assert parts["8462-4"]["value"] == 80
    assert parts["8480-6"]["system"] == UCUM

    expected = {"8867-4": (68, "/min"), "8310-5": (36.6, "Cel"), "59408-5": (98, "%"),
                "88365-2": (95, "mg/dL"), "87422-2": (130, "mg/dL")}
    for code, (value, unit) in expected.items():
        (one,) = by_code(body, code)
        assert one["valueQuantity"]["value"] == value
        assert one["valueQuantity"]["code"] == unit
        assert one["status"] == "final"
        assert one["effectiveDateTime"] == "2025-03-01"
        assert one["subject"]["reference"] == f"Patient/{patient['id']}"
        assert one["code"]["coding"][0]["system"] == LOINC
    cat = lambda code: by_code(body, code)[0]["category"][0]["coding"][0]["code"]
    assert cat("8867-4") == "vital-signs" and cat("88365-2") == "laboratory"


def test_export_only_includes_what_was_measured(client, logged_in, stepup_grant, session_factory):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2025, 3, 1), spo2=97)  # one value
    add_day(session_factory, uid, date(2025, 3, 2))  # no vitals at all
    add_day(session_factory, uid, date(2025, 3, 3), systolic_bp=130)  # half a pair
    body = export(client, logged_in.headers, stepup_grant).json()
    assert len(observations(body)) == 2
    (bp,) = by_code(body, "85354-9")
    assert [c["code"]["coding"][0]["code"] for c in bp["component"]] == ["8480-6"]


def test_patient_id_is_new_each_time(client, logged_in, stepup_grant):
    ids = []
    for _ in range(2):
        body = export(client, logged_in.headers, stepup_grant).json()
        ids.append(next(e["resource"]["id"] for e in body["entry"]
                        if e["resource"]["resourceType"] == "Patient"))
    assert ids[0] != ids[1]


# --- import ------------------------------------------------------------------


def test_round_trip_into_another_account(
    client, logged_in, register_user, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2025, 1, 1), systolic_bp=118, diastolic_bp=76,
            heart_rate=61, temperature_celsius=36.4, spo2=99, pre_glucose=90, post_glucose=120)
    add_day(session_factory, uid, date(2025, 1, 2), heart_rate=62)
    bundle = export(client, logged_in.headers, stepup_grant).json()
    original = vitals_of(client, logged_in.headers, stepup_grant)

    _, tokens = register_user()
    other = {"Authorization": f"Bearer {tokens['access_token']}"}
    result = do_import(client, other, stepup_grant, bundle)
    assert result.status_code == 200
    assert result.json()["created"] == 2

    assert vitals_of(client, other, stepup_grant) == original


def test_import_understands_other_units_and_codes(client, logged_in, stepup_grant):
    bundle = bundle_of(
        obs("8867-4", 80, "/min"),
        obs("8310-5", 98.6, "[degF]"),
        obs("2708-6", 97, "%"),
        obs("88365-2", 5.5, "mmol/L"),
        {
            "resourceType": "Observation", "status": "final",
            "code": {"coding": [{"system": LOINC, "code": "85354-9"}]},
            "effectiveDateTime": "2025-02-01",
            "component": [
                {"code": {"coding": [{"system": LOINC, "code": "8480-6"}]},
                 "valueQuantity": {"value": 121, "system": UCUM, "code": "mm[Hg]"}},
                {"code": {"coding": [{"system": LOINC, "code": "8462-4"}]},
                 "valueQuantity": {"value": 79, "system": UCUM, "code": "mm[Hg]"}},
            ],
        },
    )
    assert do_import(client, logged_in.headers, stepup_grant, bundle).json()["created"] == 1
    day = vitals_of(client, logged_in.headers, stepup_grant)["2025-02-01"]
    assert day["heart_rate"] == 80
    assert day["temperature_celsius"] == pytest.approx(37.0)
    assert day["spo2"] == 97
    assert day["pre_glucose"] == 99  # 5.5 mmol/L
    assert (day["systolic_bp"], day["diastolic_bp"]) == (121, 79)


def test_import_ignores_what_it_does_not_understand(client, logged_in, stepup_grant):
    bundle = bundle_of(
        {"resourceType": "Patient", "id": "p"},
        obs("8867-4", 70, "/min", day="2025-04-01"),  # the only usable one
        obs("8867-4", 71, "/min", day="2025-04-02", status="entered-in-error"),
        obs("8867-4", 72, "kg", day="2025-04-03"),  # wrong unit, never guessed
        obs("9999-9", 5, "mg", day="2025-04-04"),  # unknown code
        obs("8867-4", 73, "/min", day="2025-04-05", system="http://example.org"),  # not UCUM
        {"resourceType": "Observation", "status": "final",
         "code": {"coding": [{"system": LOINC, "code": "8867-4"}]},
         "valueQuantity": {"value": 74, "system": UCUM, "code": "/min"}},  # no date
    )
    result = do_import(client, logged_in.headers, stepup_grant, bundle).json()
    assert result["created"] == 1
    assert result["observations_read"] == 6 and result["values_used"] == 1


def test_latest_reading_of_a_day_wins_and_time_zone_is_kept_as_written(
    client, logged_in, stepup_grant
):
    bundle = bundle_of(
        obs("8867-4", 60, "/min", day="2025-05-01T08:00:00+08:00"),
        obs("8867-4", 90, "/min", day="2025-05-01T21:30:00+08:00"),
        obs("8867-4", 75, "/min", day="2025-05-01T12:00:00+08:00"),
    )
    do_import(client, logged_in.headers, stepup_grant, bundle)
    assert vitals_of(client, logged_in.headers, stepup_grant)["2025-05-01"]["heart_rate"] == 90


def test_skip_keeps_existing_days(client, logged_in, stepup_grant, session_factory):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2025, 6, 1), heart_rate=55)
    result = do_import(client, logged_in.headers, stepup_grant,
                       bundle_of(obs("8867-4", 99, "/min", day="2025-06-01"),
                                 obs("8867-4", 60, "/min", day="2025-06-02"))).json()
    assert (result["created"], result["skipped"], result["updated"]) == (1, 1, 0)
    assert vitals_of(client, logged_in.headers, stepup_grant)["2025-06-01"]["heart_rate"] == 55


def test_overwrite_replaces_only_the_vitals_in_the_bundle(
    client, logged_in, stepup_grant, session_factory
):
    uid = user_id(session_factory, logged_in.email)
    add_day(session_factory, uid, date(2025, 6, 1), steps=1000, heart_rate=55, spo2=98)
    result = do_import(client, logged_in.headers, stepup_grant,
                       bundle_of(obs("8867-4", 99, "/min", day="2025-06-01")),
                       on_conflict="overwrite").json()
    assert result["updated"] == 1

    day = vitals_of(client, logged_in.headers, stepup_grant)["2025-06-01"]
    assert day["heart_rate"] == 99 and day["spo2"] == 98  # spo2 not in the file
    log = export(client, logged_in.headers, stepup_grant, JSON_EXPORT).json()["records"][0]["daily_log"]
    assert log["steps"] == 1000  # the daily log is never touched


@pytest.mark.parametrize(
    "body",
    [
        {"resourceType": "Patient", "id": "x"},
        {"resourceType": "Bundle", "entry": "nope"},
        {"resourceType": "Bundle", "type": "collection",
         "entry": [{"resource": {"resourceType": "Observation"}}]},  # no status, no code
        {"hello": "world"},
    ],
)
def test_invalid_bundles_are_rejected_and_write_nothing(
    client, logged_in, stepup_grant, session_factory, body
):
    uid = user_id(session_factory, logged_in.email)
    assert do_import(client, logged_in.headers, stepup_grant, body).status_code == 422
    assert count_records(session_factory, uid) == 0


def test_a_json_list_is_not_a_bundle(client, logged_in, stepup_grant):
    stepup_grant(logged_in.headers, "import")
    response = client.post(IMPORT, headers=logged_in.headers, json=[1, 2, 3])
    assert response.status_code == 422


def test_import_is_all_or_nothing(client, logged_in, stepup_grant, session_factory, monkeypatch):
    uid = user_id(session_factory, logged_in.email)
    real = fhir.VitalSign
    calls = []

    def flaky(**kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("disk exploded")
        return real(**kwargs)

    monkeypatch.setattr(fhir, "VitalSign", flaky)
    bundle = bundle_of(*[obs("8867-4", 60 + i, "/min", day=f"2025-07-0{i + 1}") for i in range(4)])
    with pytest.raises(RuntimeError):
        do_import(client, logged_in.headers, stepup_grant, bundle)
    assert count_records(session_factory, uid) == 0


def test_nothing_recognised_creates_nothing(client, logged_in, stepup_grant):
    result = do_import(client, logged_in.headers, stepup_grant, bundle_of()).json()
    assert result["created"] == 0 and result["observations_read"] == 0
