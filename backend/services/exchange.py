# Build an export file from the database, and apply an import file to it.
from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models.user import DailyLog, DailyRecord, Goal, Profile, User, VitalSign
from backend.schemas.exchange import (
    ExchangeDailyLog,
    ExchangeGoal,
    ExchangeProfile,
    ExchangeRecord,
    ExchangeVitalSign,
    ExportFile,
)

VITAL_FIELDS = list(ExchangeVitalSign.model_fields)
LOG_FIELDS = list(ExchangeDailyLog.model_fields)
PROFILE_FIELDS = list(ExchangeProfile.model_fields)


def export_data(db: Session, user: User) -> ExportFile:
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    goal = db.query(Goal).filter(Goal.user_id == user.id).first()
    records = (
        db.query(DailyRecord)
        .filter(DailyRecord.user_id == user.id)
        .order_by(DailyRecord.record_date)
        .all()
    )
    return ExportFile(
        exported_at=datetime.now(timezone.utc),
        profile=ExchangeProfile.model_validate(
            {f: getattr(profile, f) for f in PROFILE_FIELDS}
        ) if profile else None,
        goal=ExchangeGoal(goal_text=goal.goal_text) if goal else None,
        records=[
            ExchangeRecord(
                record_date=r.record_date,
                vital_sign={f: getattr(r.vital_sign, f) for f in VITAL_FIELDS},
                daily_log={f: getattr(r.daily_log, f) for f in LOG_FIELDS},
            )
            for r in records
        ],
    )


def _new_record(user: User, item: ExchangeRecord) -> DailyRecord:
    return DailyRecord(
        user_id=user.id,
        record_date=item.record_date,
        vital_sign=VitalSign(**item.vital_sign.model_dump(), user_id=user.id),
        daily_log=DailyLog(**item.daily_log.model_dump(), user_id=user.id),
    )


def import_data(
    db: Session,
    user: User,
    data: ExportFile,
    on_conflict: Literal["skip", "overwrite"] = "skip",
    apply_profile: bool = False,
) -> dict:
    """Write the file's records for this user, all or nothing."""
    dates = [r.record_date for r in data.records]
    if len(dates) != len(set(dates)):
        raise HTTPException(
            status_code=422, detail="The file has two records for the same day."
        )

    existing = {
        r.record_date: r
        for r in db.query(DailyRecord).filter(DailyRecord.user_id == user.id)
    }
    created = updated = skipped = 0
    try:
        for item in data.records:
            current = existing.get(item.record_date)
            if current is None:
                db.add(_new_record(user, item))
                created += 1
            elif on_conflict == "overwrite":
                # Replace every value, so the day matches the file exactly
                for field, value in item.vital_sign.model_dump().items():
                    setattr(current.vital_sign, field, value)
                for field, value in item.daily_log.model_dump().items():
                    setattr(current.daily_log, field, value)
                updated += 1
            else:
                skipped += 1

        profile_applied = goal_applied = False
        if apply_profile and data.profile:
            profile = db.query(Profile).filter(Profile.user_id == user.id).first()
            if profile is None:
                profile = Profile(user_id=user.id)
                db.add(profile)
            for field, value in data.profile.model_dump().items():
                setattr(profile, field, value)
            profile_applied = True
        if apply_profile and data.goal:
            goal = db.query(Goal).filter(Goal.user_id == user.id).first()
            if goal is None:
                goal = Goal(user_id=user.id)
                db.add(goal)
            goal.goal_text = data.goal.goal_text
            goal_applied = True
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "profile_applied": profile_applied,
        "goal_applied": goal_applied,
    }
