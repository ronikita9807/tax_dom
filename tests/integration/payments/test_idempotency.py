from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.integration.helpers import count_rows, pay, read_balances, wait_for_blocked_queries
from tests.sample import (
    BALANCES,
    LOPEZ,
    NAIR,
    PINECREST,
    bulk_payment,
    payment,
)

# Spends the whole balance: a repeat that is not recognised is denied.
WHOLE_BALANCE = bulk_payment(LOPEZ, payment(NAIR, "300", "a"), payment(PINECREST, "200", "b"))


def test_repeat_returns_first_result_and_moves_no_money(client: TestClient, db: Engine) -> None:
    first = pay(client, WHOLE_BALANCE, key="key-1")
    balances = read_balances(db)

    second = pay(client, WHOLE_BALANCE, key="key-1")

    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert read_balances(db) == balances
    assert count_rows(db, "bulk_payments") == 1


def test_key_reused_for_different_request_is_denied(client: TestClient, db: Engine) -> None:
    pay(client, bulk_payment(LOPEZ, payment(NAIR, "1")), key="key-1")
    balances = read_balances(db)

    response = pay(client, bulk_payment(LOPEZ, payment(NAIR, "2")), key="key-1")

    assert response.status_code == 422
    assert response.json()["error_code"] == "idempotency_key_reused"
    assert read_balances(db) == balances


def test_denied_request_does_not_use_up_its_key(client: TestClient, db: Engine) -> None:
    request = bulk_payment(LOPEZ, payment(NAIR, "600"))
    denied = pay(client, request, key="key-1")
    with db.begin() as connection:
        connection.execute(
            text("UPDATE firms SET balance_cents = 60000 WHERE uuid = :uuid"), {"uuid": LOPEZ}
        )

    accepted = pay(client, request, key="key-1")

    assert denied.status_code == 422
    assert accepted.status_code == 201
    assert read_balances(db)[LOPEZ] == 0


def test_firms_can_use_the_same_key(client: TestClient, db: Engine) -> None:
    responses = [
        pay(client, bulk_payment(LOPEZ, payment(NAIR, "1")), key="key-1"),
        pay(client, bulk_payment(NAIR, payment(LOPEZ, "1")), key="key-1"),
    ]

    assert [response.status_code for response in responses] == [201, 201]
    assert count_rows(db, "bulk_payments") == 2


def test_requests_without_key_are_applied_every_time(client: TestClient, db: Engine) -> None:
    request = bulk_payment(LOPEZ, payment(NAIR, "1"))

    pay(client, request)
    pay(client, request)

    assert read_balances(db)[LOPEZ] == BALANCES[LOPEZ] - 200


@pytest.mark.parametrize("key", ["", "k" * 256, "tab\tinside"])
def test_invalid_key_is_rejected(client: TestClient, db: Engine, key: str) -> None:
    response = pay(client, WHOLE_BALANCE, key=key)

    assert response.status_code == 422
    assert response.json()["error_code"] == "invalid_request"
    assert read_balances(db) == BALANCES


def test_longest_key_is_accepted(client: TestClient) -> None:
    assert pay(client, WHOLE_BALANCE, key="k" * 255).status_code == 201


def test_parallel_duplicates_are_applied_once(settings: Settings, db: Engine) -> None:
    with (
        TestClient(create_app(settings)) as first,
        TestClient(create_app(settings)) as second,
        ThreadPoolExecutor(10) as executor,
    ):
        with db.begin() as gate:
            gate.execute(text("SELECT id FROM firms FOR UPDATE"))
            futures = [
                executor.submit(pay, (first, second)[i % 2], WHOLE_BALANCE, "key-1")
                for i in range(10)
            ]
            wait_for_blocked_queries(db, 10)
        responses = [future.result() for future in futures]

    assert {response.status_code for response in responses} == {201}
    assert len({response.text for response in responses}) == 1
    assert read_balances(db)[LOPEZ] == 0
    assert count_rows(db, "payments") == 2
