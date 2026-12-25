"""Authentication business workflows."""

from asyncio import to_thread

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
)
from app.modules.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
)
from app.modules.auth.security import SecurityService
from app.modules.users.enums import UserRole
from app.modules.users.schemas import UserCreate, UserResponse
from app.modules.users.service import UserService


class AuthService:
    """Coordinate registration and authentication workflows."""

    def __init__(
        self,
        session: AsyncSession,
        user_service: UserService,
        security: SecurityService,
        dummy_password_hash: str,
    ) -> None:
        self.session = session
        self.user_service = user_service
        self.security = security
        self._dummy_password_hash = dummy_password_hash

    async def register(
        self,
        data: RegisterRequest,
    ) -> UserResponse:
        """Register a new customer account."""
        password_hash = await to_thread(
            self.security.hash_password,
            data.password.get_secret_value(),
        )

        user_data = UserCreate(
            full_name=data.full_name,
            email=data.email,
            password_hash=password_hash,
            role=UserRole.CUSTOMER,
        )

        try:
            async with self.session.begin():
                user = await self.user_service.create_user(user_data)
                response = UserResponse.model_validate(user)

        except IntegrityError as exc:
            constraint_name = getattr(
                getattr(exc.orig, "diag", None),
                "constraint_name",
                None,
            )

            if constraint_name == "uq_users_email":
                raise ConflictError() from exc

            raise

        return response

    async def login(
        self,
        data: LoginRequest,
    ) -> TokenResponse:
        """Authenticate a user and issue an access token."""
        async with self.session.begin():
            user = await self.user_service.get_by_email(data.email)

        password_hash = (
            user.password_hash if user is not None else self._dummy_password_hash
        )

        password_valid = await to_thread(
            self.security.verify_password,
            data.password.get_secret_value(),
            password_hash,
        )

        if user is None or not password_valid or not self.user_service.is_active(user):
            raise AuthenticationError()

        access_token = self.security.create_access_token(user.id)

        return TokenResponse(
            access_token=access_token,
            expires_in=(self.security.settings.access_token_expire_minutes * 60),
        )
