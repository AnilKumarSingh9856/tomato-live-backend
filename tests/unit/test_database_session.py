"""Unit tests for async database engine and session lifecycle."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import DatabaseSettings
from app.infrastructure.database.session import Database


@pytest.fixture
def database_settings() -> DatabaseSettings:
    """Provide isolated database configuration."""
    return DatabaseSettings(
        url="postgresql+psycopg://test:test@localhost:5432/test_db",
        pool_size=5,
        max_overflow=5,
        pool_timeout=30,
    )


@pytest.fixture
def database(database_settings: DatabaseSettings) -> Database:
    """Create a database instance without opening real connections."""
    with (
        patch(
            "app.infrastructure.database.session.create_async_engine",
            return_value=MagicMock(spec=AsyncEngine),
        ),
        patch(
            "app.infrastructure.database.session.async_sessionmaker",
        ),
    ):
        yield Database(database_settings)


class TestDatabaseInitialization:
    """Verify engine and session factory configuration."""

    def test_engine_configuration(
        self,
        database_settings: DatabaseSettings,
    ) -> None:
        with (
            patch(
                "app.infrastructure.database.session.create_async_engine",
            ) as create_engine,
            patch(
                "app.infrastructure.database.session.async_sessionmaker",
            ),
        ):
            database = Database(database_settings)

            create_engine.assert_called_once_with(
                database_settings.url.get_secret_value(),
                pool_size=database_settings.pool_size,
                max_overflow=database_settings.max_overflow,
                pool_timeout=database_settings.pool_timeout,
                pool_pre_ping=True,
                echo=False,
                hide_parameters=True,
            )

            assert database.engine is create_engine.return_value

    def test_session_factory_configuration(
        self,
        database_settings: DatabaseSettings,
    ) -> None:
        with (
            patch(
                "app.infrastructure.database.session.create_async_engine",
            ) as create_engine,
            patch(
                "app.infrastructure.database.session.async_sessionmaker",
            ) as sessionmaker,
        ):
            database = Database(database_settings)

            sessionmaker.assert_called_once_with(
                bind=create_engine.return_value,
                expire_on_commit=False,
                autoflush=False,
            )

            assert database.session_factory is sessionmaker.return_value


class TestDatabaseSession:
    """Verify independent sessions and context management."""

    @pytest.mark.asyncio
    async def test_session_creation(
        self,
        database: Database,
    ) -> None:
        session = AsyncMock(spec=AsyncSession)
        session.__aenter__.return_value = session

        database.session_factory.return_value = session

        async with database.session() as result:
            assert result is session

        database.session_factory.assert_called_once_with()
        session.__aenter__.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_sessions_are_independent(
        self,
        database: Database,
    ) -> None:
        first_session = AsyncMock(spec=AsyncSession)
        second_session = AsyncMock(spec=AsyncSession)

        first_session.__aenter__.return_value = first_session
        second_session.__aenter__.return_value = second_session

        database.session_factory.side_effect = [
            first_session,
            second_session,
        ]

        async with (
            database.session() as first,
            database.session() as second,
        ):
            assert first is not second

        assert database.session_factory.call_count == 2

    @pytest.mark.asyncio
    async def test_session_cleanup(
        self,
        database: Database,
    ) -> None:
        session = AsyncMock(spec=AsyncSession)
        session.__aenter__.return_value = session

        database.session_factory.return_value = session

        async with database.session():
            pass

        session.__aexit__.assert_awaited_once_with(
            None,
            None,
            None,
        )

    @pytest.mark.asyncio
    async def test_session_cleanup_on_exception(
        self,
        database: Database,
    ) -> None:
        session = AsyncMock(spec=AsyncSession)
        session.__aenter__.return_value = session
        session.__aexit__.return_value = False

        database.session_factory.return_value = session

        error = RuntimeError("Database operation failed")

        with pytest.raises(RuntimeError) as exc_info:
            async with database.session():
                raise error

        assert exc_info.value is error

        session.__aexit__.assert_awaited_once()

        exception_type, exception, traceback = session.__aexit__.await_args.args

        assert exception_type is RuntimeError
        assert exception is error
        assert traceback is not None

    @pytest.mark.asyncio
    async def test_session_does_not_commit_automatically(
        self,
        database: Database,
    ) -> None:
        session = AsyncMock(spec=AsyncSession)
        session.__aenter__.return_value = session

        database.session_factory.return_value = session

        async with database.session():
            pass

        session.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_session_does_not_commit_on_exception(
        self,
        database: Database,
    ) -> None:
        session = AsyncMock(spec=AsyncSession)
        session.__aenter__.return_value = session
        session.__aexit__.return_value = False

        database.session_factory.return_value = session

        with pytest.raises(RuntimeError):
            async with database.session():
                raise RuntimeError("Operation failed")

        session.commit.assert_not_awaited()


class TestDatabaseDisposal:
    """Verify engine shutdown behaviour."""

    @pytest.mark.asyncio
    async def test_engine_disposal(
        self,
        database: Database,
    ) -> None:
        await database.dispose()

        database.engine.dispose.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_engine_disposal_propagates_exception(
        self,
        database: Database,
    ) -> None:
        database.engine.dispose.side_effect = RuntimeError("Engine disposal failed")

        with pytest.raises(
            RuntimeError,
            match="Engine disposal failed",
        ):
            await database.dispose()
