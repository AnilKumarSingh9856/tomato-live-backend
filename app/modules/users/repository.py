"""Asynchronous persistence operations for user accounts."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from app.modules.users.schemas import UserCreate


class UserRepository:
    """Manage user persistence using an injected database session."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, data: UserCreate) -> User:
        """Create a user within the current transaction."""
        user = User(**data.model_dump())

        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user)

        return user

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Retrieve a non-deleted user by primary key."""
        statement = select(User).where(
            User.id == user_id,
            User.deleted_at.is_(None),
        )

        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Retrieve a non-deleted user by normalized email."""
        statement = select(User).where(
            User.email == email.lower(),
            User.deleted_at.is_(None),
        )

        result = await self.session.execute(statement)
        return result.scalar_one_or_none()
