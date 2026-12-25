"""FastAPI application entry point."""

from fastapi import FastAPI

from app.api.exception_handlers import register_exception_handlers
from app.api.middleware import register_middleware
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.lifespan import lifespan
from app.modules.auth.router import router as auth_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    configure_logging(settings.app)

    app = FastAPI(
        title=settings.app.name,
        debug=settings.app.debug,
        lifespan=lifespan,
    )

    register_exception_handlers(app)
    register_middleware(app)

    app.include_router(
        auth_router,
        prefix="/api/v1",
    )

    return app
