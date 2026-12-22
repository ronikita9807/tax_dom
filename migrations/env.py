"""Alembic entry point; online migrations only."""

from alembic import context
from sqlalchemy import NullPool, create_engine

# Imported for their side effect: they register the tables in Base.metadata.
import tax_dom.auth.orm  # pyright: ignore[reportUnusedImport]
import tax_dom.payments.infra.orm  # noqa: F401  # pyright: ignore[reportUnusedImport]
from tax_dom.shared.db import Base
from tax_dom.shared.settings import get_settings


def run_migrations() -> None:
    # Tests pass the URL explicitly. The engine is separate from the application one, whose
    # statement timeout is too short for migrations.
    url: str = context.config.attributes.get("database_url") or str(get_settings().database_url)
    engine = create_engine(url, poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
