from pydantic import BaseModel, ConfigDict, EmailStr, TypeAdapter, field_validator
from uuid import UUID
from datetime import datetime, date
from enum import Enum
from typing import Optional


# Placeholder owner email of a local vault set up without an address. The
# email validator rejects the reserved .local name, so it is let through here.
LOCAL_OWNER_EMAIL = "owner@healthtally.local"


class GenderEnum(str, Enum):
    Male = "Male"
    Female = "Female"
    Other = "Other"


class ProfileBase(BaseModel):
    name: Optional[str] = "User"
    birthday: date | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    body_fat_percent: float | None = None
    gender: Optional[GenderEnum] = GenderEnum.Other


class ProfileCreate(ProfileBase):
    name: Optional[str] = "User"
    gender: Optional[GenderEnum] = GenderEnum.Other


class ProfileUpdate(ProfileBase):
    pass


class ProfileRead(ProfileBase):
    id: UUID
    user_id: UUID
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


# For Profile form update
class UserProfileUpdate(ProfileBase):
    email: Optional[str] = None

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value):
        if value is None or value == LOCAL_OWNER_EMAIL:
            return value
        return str(TypeAdapter(EmailStr).validate_python(value))
