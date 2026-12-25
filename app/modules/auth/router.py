"""Authentication API endpoints."""

from fastapi import APIRouter, Response, status

from app.modules.auth.dependencies import (
    AuthServiceDep,
    CurrentUserDep,
)
from app.modules.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
)
from app.modules.users.schemas import UserResponse

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a customer account",
)
async def register(
    data: RegisterRequest,
    auth_service: AuthServiceDep,
) -> UserResponse:
    """Register a new customer account."""
    return await auth_service.register(data)


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate a user",
)
async def login(
    data: LoginRequest,
    auth_service: AuthServiceDep,
    response: Response,
) -> TokenResponse:
    """Authenticate credentials and issue an access token."""
    token = await auth_service.login(data)

    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"

    return token


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve the current authenticated user",
)
async def get_me(
    current_user: CurrentUserDep,
) -> UserResponse:
    """Return the current authenticated user's profile."""
    return UserResponse.model_validate(current_user)
