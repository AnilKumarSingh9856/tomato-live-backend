"""Application resource initialization and cleanup."""

from asyncio import to_thread
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from secrets import token_urlsafe

from fastapi import FastAPI

from app.core.config import get_settings
from app.infrastructure.database.session import Database
from app.modules.auth.security import SecurityService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application resources throughout the process lifecycle."""
    settings = get_settings()
    database = Database(settings.database)

    try:
        security = SecurityService(settings.auth)

        dummy_password_hash = await to_thread(
            security.hash_password,
            token_urlsafe(32),
        )

        app.state.database = database
        app.state.security = security
        app.state.dummy_password_hash = dummy_password_hash

        yield

    finally:
        await database.dispose()
