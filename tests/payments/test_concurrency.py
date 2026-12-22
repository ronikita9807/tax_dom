"""Races between requests that are served by two instances with separate connection pools."""

from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.database import count_rows, read_balances, wait_for_blocked_queries
from tests.payments.sample import BALANCES, LOPEZ, NAIR, PINECREST, bulk_payment, payment


@pytest.fixture
def instances(settings: Settings, db: Engine) -> Iterator[tuple[TestClient, TestClient]]:
    with TestClient(create_app(settings)) as first, TestClient(create_app(settings)) as second:
        yield first, second


def test_simultaneous_requests_cannot_spend_the_same_money(
    instances: tuple[TestClient, TestClient], db: Engine
) -> None:
    # Lopez has 500.00, enough for five of the twenty requests.
    request = bulk_payment(LOPEZ, payment(NAIR, "60"), payment(PINECREST, "40"))

    with ThreadPoolExecutor(20) as executor:
        # All requests are in flight before any of them can read the balance.
        with db.begin() as gate:
            gate.execute(text("SELECT id FROM firms FOR UPDATE"))
            futures = [
                executor.submit(instances[i % 2].post, "/bulk-payments", json=request)
                for i in range(20)
            ]
            wait_for_blocked_queries(db, 20)
        responses = [future.result() for future in futures]

    assert Counter(response.status_code for response in responses) == {201: 5, 422: 15}
    assert read_balances(db) == {
        LOPEZ: 0,
        NAIR: BALANCES[NAIR] + 5 * 6_000,
        PINECREST: BALANCES[PINECREST] + 5 * 4_000,
    }
    assert count_rows(db, "bulk_payments") == 5
    assert count_rows(db, "payments") == 10


def test_firms_are_locked_in_id_order_whoever_pays(client: TestClient, db: Engine) -> None:
    """The order is what prevents deadlocks, so check it directly instead of hoping for a race."""
    with db.begin() as connection:
        # Nair gets the lowest id but stays last both by uuid and by position in the table, so
        # neither an index scan nor a table scan returns the firms in the order of ids.
        connection.execute(text("UPDATE firms SET id = 0 WHERE uuid = :uuid"), {"uuid": NAIR})
    request = bulk_payment(LOPEZ, payment(PINECREST, "1"), payment(NAIR, "1"))

    with ThreadPoolExecutor(1) as executor:
        with db.begin() as other_transaction:
            other_transaction.execute(
                text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": PINECREST}
            )
            future = executor.submit(client.post, "/bulk-payments", json=request)
            wait_for_blocked_queries(db, 1)
            # Ids are Nair < Pinecrest < Lopez: the request holds Nair and waits for Pinecrest.
            free = other_transaction.execute(
                text("SELECT uuid FROM firms WHERE uuid <> :uuid FOR UPDATE SKIP LOCKED"),
                {"uuid": PINECREST},
            ).scalars()
            assert list(free) == [LOPEZ]
        response = future.result()

    assert response.status_code == 201


def test_firms_paying_each_other_do_not_deadlock(
    instances: tuple[TestClient, TestClient], db: Engine
) -> None:
    requests: list[dict[str, Any]] = [
        bulk_payment(PINECREST, payment(LOPEZ, "1"), payment(NAIR, "2")),
        bulk_payment(LOPEZ, payment(NAIR, "3"), payment(PINECREST, "1")),
        bulk_payment(NAIR, payment(PINECREST, "2"), payment(LOPEZ, "3")),
    ]

    with ThreadPoolExecutor(20) as executor:
        futures = [
            executor.submit(instances[i % 2].post, "/bulk-payments", json=requests[i % 3])
            for i in range(150)
        ]
        responses = [future.result() for future in futures]

    assert Counter(response.status_code for response in responses) == {201: 150}
    # Every firm pays as much as it receives, so any lost update would show here.
    assert read_balances(db) == BALANCES
    assert count_rows(db, "payments") == 300
