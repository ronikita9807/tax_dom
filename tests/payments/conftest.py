from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.auth.api_keys import hash_api_key
from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.sample import API_KEYS, BALANCES


@pytest.fixture
def db(engine: Engine) -> Engine:
    """The database with the three firms of the brief and their API keys."""
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO firms (name, balance_cents, uuid) VALUES (:uuid, :balance, :uuid)"),
            [{"uuid": uuid, "balance": balance} for uuid, balance in BALANCES.items()],
        )
        connection.execute(
            text(
                "INSERT INTO api_keys (firm_id, key_hash) SELECT id, :hash FROM firms "
                "WHERE uuid = :uuid"
            ),
            [{"uuid": uuid, "hash": hash_api_key(key)} for uuid, key in API_KEYS.items()],
        )
    return engine


@pytest.fixture
def client(settings: Settings, db: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client
