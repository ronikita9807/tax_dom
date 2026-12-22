from collections.abc import Iterator

import pytest
from alembic import command
from sqlalchemy import NullPool, create_engine, inspect, make_url, text
from testcontainers.community.postgres import PostgresContainer

from tests.integration.conftest import build_alembic_config


@pytest.fixture
def empty_database_url(postgres: PostgresContainer) -> Iterator[str]:
    server_url = make_url(postgres.get_connection_url())
    server = create_engine(server_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text("CREATE DATABASE migration_test"))
        yield server_url.set(database="migration_test").render_as_string(hide_password=False)
        connection.execute(text("DROP DATABASE migration_test"))


def test_migrated_schema_matches_orm_models(database_url: str) -> None:
    command.check(build_alembic_config(database_url))


def test_migrations_can_be_reverted_and_reapplied(empty_database_url: str) -> None:
    config = build_alembic_config(empty_database_url)
    engine = create_engine(empty_database_url, poolclass=NullPool)

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    tables_after_downgrade = inspect(engine).get_table_names()
    command.upgrade(config, "head")

    assert tables_after_downgrade == ["alembic_version"]
    assert set(inspect(engine).get_table_names()) == {
        "alembic_version",
        "api_keys",
        "bulk_payments",
        "firms",
        "payments",
    }
