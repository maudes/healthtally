# Support panda charts
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from backend.models.user import DailyRecord, VitalSign, User
from backend.schemas.chart import VitalSignChart
from backend.routers.auth import get_current_user
from backend.db import get_db
from datetime import date, datetime, time

router = APIRouter()


# Provide df for charts in streamlit
@router.get("/me", response_model=list[VitalSignChart])
def get_chart_date(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(None),
    end: date = Query(None),

):
    # Charts follow the day the record is for, not the moment the row was
    # saved: imported or back-filled days would otherwise pile up on one date
    user_query = (
        db.query(DailyRecord, VitalSign)
        .join(VitalSign, DailyRecord.vital_sign_id == VitalSign.id)
        .filter(DailyRecord.user_id == user.id)
    )
    if start:
        user_query = user_query.filter(DailyRecord.record_date >= start)
    if end:
        user_query = user_query.filter(DailyRecord.record_date <= end)

    rows = user_query.order_by(DailyRecord.record_date).all()

    return [{
        "created_at": datetime.combine(daily.record_date, time.min),
        "user_id": vital.user_id,
        "systolic_bp": vital.systolic_bp,
        "diastolic_bp": vital.diastolic_bp,
        "pre_glucose": vital.pre_glucose,
        "post_glucose": vital.post_glucose,
        "heart_rate": vital.heart_rate,
        "temperature_celsius": vital.temperature_celsius,
        "spo2": vital.spo2,
    } for daily, vital in rows]
