"""Authentication request and response schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator

from app.modules.users.schemas import UserBase


class RegisterRequest(UserBase):
    """Public customer registration request."""

    password: SecretStr

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        """Enforce password length requirements."""
        password = value.get_secret_value()

        if not 15 <= len(password) <= 128:
            raise ValueError("Password must contain between 15 and 128 characters")

        return value


class LoginRequest(BaseModel):
    """Email and password authentication request."""

    model_config = ConfigDict(
        extra="forbid",
        hide_input_in_errors=True,
    )

    email: EmailStr
    password: SecretStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        """Normalize email for account lookup."""
        return value.lower()

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        """Reject empty or excessively large passwords."""
        if not 1 <= len(value.get_secret_value()) <= 128:
            raise ValueError("Invalid password length")

        return value


class TokenResponse(BaseModel):
    """OAuth2-compatible bearer access token response."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(gt=0)
