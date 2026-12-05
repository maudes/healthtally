# FHIR R4B Bundle export and import of the vital signs HealthTally keeps.
# Only blood pressure, heart rate, temperature, SpO2 and glucose are
# exchanged. The profile, goal and daily log have no vital-sign meaning and
# stay in the JSON export.
from datetime import date, datetime, time, timezone
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from fhir.resources.R4B.bundle import Bundle
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.models.user import DailyLog, DailyRecord, Profile, User, VitalSign
from backend.services import fhir_codes as codes
from backend.services.fhir_codes import (
    BP_PANEL_CODE,
    BP_PANEL_DISPLAY,
    CATEGORY_SYSTEM,
    DIASTOLIC,
    LOINC,
    SINGLE,
    SYSTOLIC,
    UCUM,
)

MAX_ENTRIES = 200_000
ACCEPTED_STATUS = {"final", "amended", "corrected"}
GENDER_OUT = {"Male": "male", "Female": "female", "Other": "other"}


# --- export ------------------------------------------------------------


def _quantity(measure, value) -> dict:
    return {"value": value, "unit": measure.unit, "system": UCUM, "code": measure.ucum}


def _coding(code: str, display: str) -> dict:
    return {"coding": [{"system": LOINC, "code": code, "display": display}]}


def _observation(patient_id: str, day: date, category: str, code: dict, **rest) -> dict:
    return {
        "resourceType": "Observation",
        "id": str(uuid4()),
        "status": "final",
        "category": [{"coding": [{"system": CATEGORY_SYSTEM, "code": category}]}],
        "code": code,
        "subject": {"reference": f"Patient/{patient_id}"},
        "effectiveDateTime": day.isoformat(),
        **rest,
    }


def export_bundle(db: Session, user: User) -> dict:
    # A fresh random id per export: the file carries no account identity
    patient_id = str(uuid4())
    patient = {"resourceType": "Patient", "id": patient_id}
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if profile is not None:
        gender = getattr(profile.gender, "value", profile.gender)
        patient["gender"] = GENDER_OUT.get(gender, "unknown")
        if profile.birthday:
            patient["birthDate"] = profile.birthday.isoformat()

    resources = [patient]
    records = (
        db.query(DailyRecord)
        .filter(DailyRecord.user_id == user.id)
        .order_by(DailyRecord.record_date)
        .all()
    )
    for record in records:
        vitals = record.vital_sign
        day = record.record_date

        components = [
            {"code": _coding(m.code, m.display),
             "valueQuantity": _quantity(m, getattr(vitals, m.field))}
            for m in (SYSTOLIC, DIASTOLIC)
            if getattr(vitals, m.field) is not None
        ]
        if components:
            resources.append(_observation(
                patient_id, day, "vital-signs",
                _coding(BP_PANEL_CODE, BP_PANEL_DISPLAY),
                component=components,
            ))
        for m in SINGLE:
            value = getattr(vitals, m.field)
            if value is not None:
                resources.append(_observation(
                    patient_id, day, m.category, _coding(m.code, m.display),
                    valueQuantity=_quantity(m, value),
                ))

    bundle = Bundle.model_validate({
        "resourceType": "Bundle",
        "type": "collection",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "entry": [
            {"fullUrl": f"urn:uuid:{r['id']}", "resource": r} for r in resources
        ],
    })
    return bundle.model_dump(mode="json", exclude_none=True)


# --- import ------------------------------------------------------------


def _fail(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _day_and_key(obs):
    """(date, sort key) of when the observation was taken, or None."""
    when = obs.effectiveDateTime or obs.effectiveInstant
    if when is None and obs.effectivePeriod is not None:
        when = obs.effectivePeriod.start
    if when is None:
        return None
    if isinstance(when, datetime):
        return when.date(), when.replace(tzinfo=None)  # the date as written
    return when, datetime.combine(when, time.min)


def _has_loinc(codeable, wanted: str) -> bool:
    return any(
        c.system == LOINC and c.code == wanted for c in (codeable.coding or [])
    )


def _loinc_measure(codeable):
    for c in codeable.coding or []:
        if c.system == LOINC and c.code in codes.BY_CODE:
            return codes.BY_CODE[c.code]
    return None


def _quantity_value(measure, quantity):
    if quantity is None or quantity.value is None:
        return None
    # Prefer the UCUM code; fall back to the unit text only if no system
    unit = quantity.code if quantity.system == UCUM else None
    return codes.convert(measure, float(quantity.value), unit)


def parse_bundle(raw: dict):
    """Read a Bundle into {day: {column: value}} plus counts. Anything
    that is not understood is ignored and counted, never guessed."""
    try:
        bundle = Bundle.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise _fail(f"Not a valid FHIR R4 Bundle ({where}: {first['msg']}).")
    entries = bundle.entry or []
    if len(entries) > MAX_ENTRIES:
        raise _fail("The Bundle has too many entries.")

    best = {}  # (day, column) -> (when, value): the latest reading wins
    read = used = 0
    for entry in entries:
        obs = entry.resource
        if obs is None or obs.get_resource_type() != "Observation":
            continue
        read += 1
        if obs.status not in ACCEPTED_STATUS:
            continue
        when = _day_and_key(obs)
        if when is None:
            continue
        day, key = when

        readings = []
        if _has_loinc(obs.code, BP_PANEL_CODE):
            for part in obs.component or []:
                m = _loinc_measure(part.code)
                if m in (SYSTOLIC, DIASTOLIC):
                    readings.append((m, _quantity_value(m, part.valueQuantity)))
        else:
            m = _loinc_measure(obs.code)
            if m is not None and m not in (SYSTOLIC, DIASTOLIC):
                readings.append((m, _quantity_value(m, obs.valueQuantity)))

        for m, value in readings:
            if value is None:
                continue
            used += 1
            slot = (day, m.field)
            if slot not in best or key >= best[slot][0]:
                best[slot] = (key, value)

    days = {}
    for (day, field), (_, value) in best.items():
        days.setdefault(day, {})[field] = value
    return days, {"observations_read": read, "values_used": used}


def import_bundle(
    db: Session,
    user: User,
    raw: dict,
    on_conflict: Literal["skip", "overwrite"] = "skip",
) -> dict:
    """Add the Bundle's vitals to this user's daily records, all or
    nothing. Overwrite replaces only the vital signs the Bundle provides;
    the daily log is never touched."""
    days, counts = parse_bundle(raw)
    existing = {
        r.record_date: r
        for r in db.query(DailyRecord).filter(DailyRecord.user_id == user.id)
    }
    created = updated = skipped = 0
    try:
        for day in sorted(days):
            values = days[day]
            current = existing.get(day)
            if current is None:
                db.add(DailyRecord(
                    user_id=user.id,
                    record_date=day,
                    vital_sign=VitalSign(user_id=user.id, **values),
                    daily_log=DailyLog(user_id=user.id),
                ))
                created += 1
            elif on_conflict == "overwrite":
                for field, value in values.items():
                    setattr(current.vital_sign, field, value)
                updated += 1
            else:
                skipped += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        **counts,
    }
