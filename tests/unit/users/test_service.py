from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import uuid7

import pytest

from app.modules.users.enums import AccountStatus, UserRole
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UserCreate
from app.modules.users.service import UserService


@pytest.fixture
def repository():
    return MagicMock(spec=UserRepository)


@pytest.fixture
def service(repository):
    return UserService(repository)


class TestUserService:
    @pytest.mark.asyncio
    async def test_create_user(self, service, repository):
        data = UserCreate(
            full_name="Test User",
            email="test@example.com",
            password_hash="test-hash",
            role=UserRole.CUSTOMER,
        )

        expected = MagicMock(spec=User)
        repository.create.return_value = expected

        assert await service.create_user(data) is expected

        repository.create.assert_awaited_once_with(data)

    @pytest.mark.asyncio
    async def test_get_by_id(self, service, repository):
        user_id = uuid7()
        expected = MagicMock(spec=User)

        repository.get_by_id.return_value = expected

        assert await service.get_by_id(user_id) is expected

        repository.get_by_id.assert_awaited_once_with(user_id)

    @pytest.mark.asyncio
    async def test_get_by_email(self, service, repository):
        email = "test@example.com"
        expected = MagicMock(spec=User)

        repository.get_by_email.return_value = expected

        assert await service.get_by_email(email) is expected

        repository.get_by_email.assert_awaited_once_with(email)

    @pytest.mark.parametrize(
        ("status", "deleted", "expected"),
        [
            (AccountStatus.ACTIVE, False, True),
            (AccountStatus.INACTIVE, False, False),
            (AccountStatus.SUSPENDED, False, False),
            (AccountStatus.ACTIVE, True, False),
            (AccountStatus.INACTIVE, True, False),
            (AccountStatus.SUSPENDED, True, False),
        ],
    )
    def test_account_eligibility(self, service, status, deleted, expected):
        user = MagicMock(spec=User)
        user.status = status
        user.deleted_at = datetime.now(UTC) if deleted else None

        assert service.is_active(user) is expected
