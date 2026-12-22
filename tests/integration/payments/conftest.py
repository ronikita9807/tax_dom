from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.integration.helpers import seed_firms


@pytest.fixture
def db(engine: Engine) -> Engine:
    """The database filled with the three firms of the brief."""
    seed_firms(engine)
    return engine


@pytest.fixture
def client(settings: Settings, db: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client
