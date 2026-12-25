"""User data validation and response schemas."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    StringConstraints,
    field_validator,
)

from app.modules.users.enums import AccountStatus, UserRole

FullName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
    ),
]


class UserBase(BaseModel):
    """Common user identity fields."""

    model_config = ConfigDict(extra="forbid")

    full_name: FullName
    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        """Normalize email for consistent account identification."""
        return value.lower()


class UserCreate(UserBase):
    """Internal contract for creating a user account."""

    password_hash: Annotated[
        str,
        StringConstraints(min_length=1, max_length=255),
    ]
    role: UserRole
    status: AccountStatus = AccountStatus.ACTIVE


class UserResponse(UserBase):
    """Public representation of a user account."""

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )

    id: UUID
    role: UserRole
    status: AccountStatus
    created_at: datetime
    updated_at: datetime
