"""Authentication dependencies and authorization guards."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.dependencies import SessionDep
from app.core.exceptions import (
    AuthenticationError,
    PermissionDeniedError,
)
from app.modules.auth.security import SecurityService
from app.modules.auth.service import AuthService
from app.modules.users.enums import UserRole
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.service import UserService

bearer_scheme = HTTPBearer(auto_error=False)


def get_security(request: Request) -> SecurityService:
    """Retrieve the application-scoped security service."""
    return request.app.state.security


SecurityDep = Annotated[
    SecurityService,
    Depends(get_security),
]


async def get_user_service(
    session: SessionDep,
) -> UserService:
    """Construct a request-scoped user service."""
    repository = UserRepository(session)
    return UserService(repository)


UserServiceDep = Annotated[
    UserService,
    Depends(get_user_service),
]


async def get_auth_service(
    request: Request,
    session: SessionDep,
    user_service: UserServiceDep,
    security: SecurityDep,
) -> AuthService:
    """Construct a request-scoped authentication service."""
    return AuthService(
        session=session,
        user_service=user_service,
        security=security,
        dummy_password_hash=request.app.state.dummy_password_hash,
    )


AuthServiceDep = Annotated[
    AuthService,
    Depends(get_auth_service),
]


async def get_current_user(
    session: SessionDep,
    user_service: UserServiceDep,
    security: SecurityDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
) -> User:
    """Authenticate the request and resolve its current user."""
    if credentials is None:
        raise AuthenticationError()

    try:
        user_id = security.decode_access_token(credentials.credentials)
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError() from exc

    async with session.begin():
        user = await user_service.get_by_id(user_id)

        if user is None or not user_service.is_active(user):
            raise AuthenticationError()

    return user


CurrentUserDep = Annotated[
    User,
    Depends(get_current_user),
]


def require_roles(
    *roles: UserRole,
) -> Callable[..., Coroutine[Any, Any, User]]:
    """Require the authenticated user to have an allowed role."""
    if not roles:
        raise ValueError("At least one role must be specified")

    allowed_roles = frozenset(roles)

    async def check_roles(
        current_user: CurrentUserDep,
    ) -> User:
        if current_user.role not in allowed_roles:
            raise PermissionDeniedError()

        return current_user

    return check_roles
