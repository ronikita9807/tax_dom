from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.sample import BALANCES


@pytest.fixture
def db(engine: Engine) -> Engine:
    """The database with the three firms of the brief."""
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO firms (name, balance_cents, uuid) VALUES (:uuid, :balance, :uuid)"),
            [{"uuid": uuid, "balance": balance} for uuid, balance in BALANCES.items()],
        )
    return engine


@pytest.fixture
def client(settings: Settings, db: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client
