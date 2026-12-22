"""The repository against tables filled with known data, without the HTTP layer."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from tax_dom.auth.api_keys import find_firm_by_api_key
from tax_dom.payments.domain import Firm
from tax_dom.payments.infra.repository import PostgreSQLPaymentsRepository
from tests.integration.helpers import api_key_of, seed_firms
from tests.sample import LOPEZ, NAIR, PINECREST, UNKNOWN


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    seed_firms(engine, {NAIR: 700, PINECREST: 0, LOPEZ: 5_000_000_000})
    with Session(engine) as session:
        yield session


def test_lock_firms_returns_existing_firms_with_balances_in_id_order(session: Session) -> None:
    repository = PostgreSQLPaymentsRepository(session)

    firms = repository.lock_firms([UUID(LOPEZ), UUID(UNKNOWN), UUID(NAIR)])

    assert firms == [Firm(1, UUID(NAIR), 700), Firm(3, UUID(LOPEZ), 5_000_000_000)]


def test_api_key_is_resolved_to_its_own_firm(session: Session) -> None:
    assert find_firm_by_api_key(session, api_key_of(PINECREST)) == UUID(PINECREST)
    assert find_firm_by_api_key(session, api_key_of(UNKNOWN)) is None
