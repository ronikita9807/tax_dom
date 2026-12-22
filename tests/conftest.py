import os
import sys
from collections.abc import Iterator

import pytest
from testcontainers.community.postgres import PostgresContainer

from tax_dom.shared.settings import Settings

if sys.platform == "darwin":
    # Docker runs in a VM on macOS: the host socket path cannot be mounted into the cleanup
    # container of testcontainers, while the standard path exists inside the VM.
    os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    with PostgresContainer("postgres:17-alpine", driver="psycopg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings.model_validate({"database_url": database_url})
