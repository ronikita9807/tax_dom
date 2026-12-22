from collections.abc import Iterator

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config

from tax_dom.shared.settings import Settings

# The cleanup container (Ryuk) fails at random: testcontainers may ask for its port before Docker
# has published it. The fixture below removes the database itself; only a killed run leaks it.
testcontainers_config.ryuk_disabled = True


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    with PostgresContainer("postgres:17-alpine", driver="psycopg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings.model_validate({"database_url": database_url})
