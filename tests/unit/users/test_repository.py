from unittest.mock import AsyncMock, MagicMock
from uuid import uuid7

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.enums import UserRole
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UserCreate


@pytest.fixture
def session():
    return MagicMock(spec=AsyncSession)


@pytest.fixture
def repository(session):
    return UserRepository(session)


@pytest.fixture
def user_data():
    return UserCreate(
        full_name="Test User",
        email="test@example.com",
        password_hash="test-hash",
        role=UserRole.CUSTOMER,
    )


class TestUserRepository:
    @pytest.mark.asyncio
    async def test_create(self, repository, session, user_data):
        user = await repository.create(user_data)

        assert isinstance(user, User)
        assert user.email == user_data.email
        assert user.role == user_data.role

        session.add.assert_called_once_with(user)
        session.flush.assert_awaited_once()
        session.refresh.assert_awaited_once_with(user)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_get_by_id(self, repository, session):
        user_id = uuid7()
        expected = MagicMock(spec=User)

        result = MagicMock()
        result.scalar_one_or_none.return_value = expected
        session.execute = AsyncMock(return_value=result)

        user = await repository.get_by_id(user_id)

        assert user is expected
        session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_by_email(self, repository, session):
        expected = MagicMock(spec=User)

        result = MagicMock()
        result.scalar_one_or_none.return_value = expected
        session.execute = AsyncMock(return_value=result)

        user = await repository.get_by_email("TEST@EXAMPLE.COM")

        assert user is expected
        session.execute.assert_awaited_once()

        statement = session.execute.call_args.args[0]
        parameters = statement.compile().params

        assert "test@example.com" in parameters.values()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method", ["get_by_id", "get_by_email"])
    async def test_user_not_found(self, repository, session, method):
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        session.execute = AsyncMock(return_value=result)

        value = uuid7() if method == "get_by_id" else "test@example.com"

        assert await getattr(repository, method)(value) is None

    @pytest.mark.asyncio
    async def test_create_propagates_database_error(
        self, repository, session, user_data
    ):
        session.flush.side_effect = RuntimeError("Database failure")

        with pytest.raises(RuntimeError, match="Database failure"):
            await repository.create(user_data)

        session.commit.assert_not_awaited()
        session.rollback.assert_not_awaited()
        session.refresh.assert_not_awaited()
