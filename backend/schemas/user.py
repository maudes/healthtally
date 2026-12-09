from pydantic import BaseModel, EmailStr, ConfigDict, field_validator
from uuid import UUID
from datetime import datetime
from backend.schemas.profile import ProfileRead
from typing import Optional


# Shared elements of the User schema; not DB auto-generated
class UserBase(BaseModel):
    email: EmailStr
    is_verified: bool = False


# Receive form the front-end
class UserCreate(UserBase):
    pass


# User could change later
class UserUpdate(BaseModel):
    email: EmailStr


# Auto-created by DB; return to the front-end
class UserRead(UserBase):
    # Output only: plain text, so a stored address is never rejected on the way out
    email: str
    id: UUID
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)
    # Allow to use object instead of Dict


# For verification only
class VerifyRequest(BaseModel):
    otp: str
    token: str  # handled by front-end in request body

    @field_validator("otp")
    def otp_validator(cls, otp_str):
        if not otp_str.isdigit() or len(otp_str) != 8:
            raise ValueError("The OTP must be 8 digits.")
        return otp_str


class UserLogin(BaseModel):
    email: EmailStr


# User with the profile. Goals and daily records have their own endpoints
# (/api/goal, /api/record, /api/history), so they are not loaded here.
class UserContext(UserRead):
    profile: Optional[ProfileRead] = None

    model_config = ConfigDict(from_attributes=True)
