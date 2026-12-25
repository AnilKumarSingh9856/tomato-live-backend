"""Business operations for user accounts."""

from uuid import UUID

from app.modules.users.enums import AccountStatus
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UserCreate


class UserService:
    """Manage user accounts and account eligibility."""

    def __init__(self, repository: UserRepository) -> None:
        self.repository = repository

    async def create_user(self, data: UserCreate) -> User:
        """Create a user within the caller's transaction."""
        return await self.repository.create(data)

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Retrieve a non-deleted user by identifier."""
        return await self.repository.get_by_id(user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Retrieve a non-deleted user by email."""
        return await self.repository.get_by_email(email)

    @staticmethod
    def is_active(user: User) -> bool:
        """Determine whether an account is eligible for use."""
        return user.status == AccountStatus.ACTIVE and user.deleted_at is None
