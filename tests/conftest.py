from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, NullPool, create_engine, text
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config

from tax_dom.shared.settings import Settings

PYPROJECT = Path(__file__).parent.parent / "pyproject.toml"

# The cleanup container (Ryuk) fails at random: testcontainers may ask for its port before Docker
# has published it. The fixture below removes the database itself; only a killed run leaks it.
testcontainers_config.ryuk_disabled = True


def build_alembic_config(database_url: str) -> Config:
    config = Config(toml_file=PYPROJECT)
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:17-alpine", driver="psycopg") as container:
        yield container


@pytest.fixture(scope="session")
def database_url(postgres: PostgresContainer) -> str:
    """URL of the shared test database, migrated to the latest revision."""
    url = postgres.get_connection_url()
    command.upgrade(build_alembic_config(url), "head")
    return url


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings.model_validate({"database_url": database_url})


@pytest.fixture
def connection(database_url: str) -> Iterator[Connection]:
    """A connection whose changes are rolled back after the test."""
    with create_engine(database_url, poolclass=NullPool).connect() as connection:
        yield connection


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    """An engine for tests that commit; all tables are emptied afterwards."""
    engine = create_engine(database_url, poolclass=NullPool)
    yield engine
    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE firms, bulk_payments, payments, api_keys RESTART IDENTITY")
        )
