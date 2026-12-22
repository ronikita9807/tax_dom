import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from anyio.to_thread import current_default_thread_limiter
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from tax_dom.payments.api import router as payments_router
from tax_dom.shared.db import build_engine
from tax_dom.shared.error_handlers import register_error_handlers
from tax_dom.shared.health import router as health_router
from tax_dom.shared.settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application; run it with ``uvicorn --factory tax_dom.main:create_app``."""
    app_settings = settings or get_settings()
    # Uvicorn configures only its own loggers; without this, INFO records of ours are dropped.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        # Handlers run in this thread pool and each needs at most one connection. With more
        # threads than connections the surplus would only wait for the pool and time out.
        # This holds only if a handler ends its transaction before returning: FastAPI validates
        # the response in the same pool, while the session is still open.
        current_default_thread_limiter().total_tokens = (
            app_settings.db_pool_size + app_settings.db_max_overflow
        )
        engine = build_engine(app_settings)
        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Firm Payments", version="0.1.0", lifespan=lifespan)
    register_error_handlers(app)
    app.include_router(payments_router)
    app.include_router(health_router)
    return app
