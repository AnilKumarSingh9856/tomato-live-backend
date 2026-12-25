from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid7

import pytest
from pydantic import ValidationError

from app.modules.users.enums import AccountStatus, UserRole
from app.modules.users.schemas import (
    UserBase,
    UserCreate,
    UserResponse,
)


@pytest.fixture
def user_data():
    return {
        "full_name": "Test User",
        "email": "test@example.com",
        "password_hash": "test-hash",
        "role": UserRole.CUSTOMER,
    }


class TestUserBase:
    def test_valid_user(self):
        user = UserBase(
            full_name="Test User",
            email="test@example.com",
        )

        assert user.full_name == "Test User"

    def test_email_normalization(self):
        user = UserBase(
            full_name="Test User",
            email="TEST@EXAMPLE.COM",
        )

        assert user.email == "test@example.com"

    def test_name_whitespace_removed(self):
        user = UserBase(
            full_name="  Test User  ",
            email="test@example.com",
        )

        assert user.full_name == "Test User"

    @pytest.mark.parametrize("name", ["", "   ", "a" * 101])
    def test_invalid_name(self, name):
        with pytest.raises(ValidationError):
            UserBase(full_name=name, email="test@example.com")

    @pytest.mark.parametrize(
        "email",
        ["", "invalid", "test@", "@example.com"],
    )
    def test_invalid_email(self, email):
        with pytest.raises(ValidationError):
            UserBase(full_name="Test User", email=email)

    def test_unknown_field_rejected(self):
        with pytest.raises(ValidationError):
            UserBase(
                full_name="Test User",
                email="test@example.com",
                unknown_field=True,
            )


class TestUserCreate:
    def test_default_status(self, user_data):
        user = UserCreate(**user_data)

        assert user.status == AccountStatus.ACTIVE

    def test_role_required(self, user_data):
        user_data.pop("role")

        with pytest.raises(ValidationError):
            UserCreate(**user_data)

    def test_invalid_role(self, user_data):
        user_data["role"] = "superadmin"

        with pytest.raises(ValidationError):
            UserCreate(**user_data)

    def test_invalid_status(self, user_data):
        user_data["status"] = "unknown"

        with pytest.raises(ValidationError):
            UserCreate(**user_data)

    @pytest.mark.parametrize("password_hash", ["", "a" * 256])
    def test_invalid_password_hash(self, user_data, password_hash):
        user_data["password_hash"] = password_hash

        with pytest.raises(ValidationError):
            UserCreate(**user_data)


class TestUserResponse:
    def test_response_from_attributes(self, user_data):
        now = datetime.now(UTC)

        user = SimpleNamespace(
            **user_data,
            id=uuid7(),
            status=AccountStatus.ACTIVE,
            created_at=now,
            updated_at=now,
            deleted_at=None,
            created_by=None,
            updated_by=None,
            deleted_by=None,
        )

        response = UserResponse.model_validate(user)

        assert response.id == user.id
        assert response.email == user.email

        serialized = response.model_dump()

        assert "password_hash" not in serialized
        assert "deleted_at" not in serialized
        assert "created_by" not in serialized
        assert "updated_by" not in serialized
        assert "deleted_by" not in serialized
