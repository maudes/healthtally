# The HealthTally export file (JSON). Import checks the whole file against
# these models before anything is written.
# Values are only type-checked, not range-checked: the app never limited
# them, so a range here could reject a file the app itself exported.
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.schemas.dailyrecord import DailyLogBase, VitalSignBase
from backend.schemas.profile import GenderEnum

FORMAT = "healthtally-export"
VERSION = 1
MAX_RECORDS = 50_000
MAX_TEXT = 10_000


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExchangeVitalSign(VitalSignBase, _Strict):
    pass


class ExchangeDailyLog(DailyLogBase, _Strict):
    meals_text: Optional[str] = Field(None, max_length=MAX_TEXT)
    bowel_status: Optional[str] = Field(None, max_length=MAX_TEXT)
    notes: Optional[str] = Field(None, max_length=MAX_TEXT)


class ExchangeRecord(_Strict):
    record_date: date
    vital_sign: ExchangeVitalSign = Field(default_factory=ExchangeVitalSign)
    daily_log: ExchangeDailyLog = Field(default_factory=ExchangeDailyLog)


class ExchangeProfile(_Strict):
    name: str = Field("User", min_length=1, max_length=50)
    birthday: Optional[date] = None
    height_cm: Optional[float] = None
    weight_kg: Optional[float] = None
    body_fat_percent: Optional[float] = None
    gender: GenderEnum = GenderEnum.Other


class ExchangeGoal(_Strict):
    goal_text: str = Field(..., max_length=MAX_TEXT)


class ExportFile(_Strict):
    format: Literal["healthtally-export"] = FORMAT
    version: Literal[1] = VERSION
    exported_at: Optional[datetime] = None
    profile: Optional[ExchangeProfile] = None
    goal: Optional[ExchangeGoal] = None
    records: list[ExchangeRecord] = Field(default_factory=list, max_length=MAX_RECORDS)
