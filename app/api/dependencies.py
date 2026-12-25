"""Shared API dependency providers."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.database.session import Database


def get_database(request: Request) -> Database:
    """Retrieve the application-scoped database instance."""
    return request.app.state.database


DatabaseDep = Annotated[Database, Depends(get_database)]


async def get_db_session(
    database: DatabaseDep,
) -> AsyncIterator[AsyncSession]:
    """Provide a request-scoped asynchronous database session."""
    async with database.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
