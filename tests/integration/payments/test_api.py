import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.integration.helpers import (
    api_key_of,
    count_rows,
    pay,
    read_balances,
    wait_for_blocked_queries,
)
from tests.sample import (
    BALANCES,
    LOPEZ,
    NAIR,
    PINECREST,
    SAMPLE_REQUEST,
    UNKNOWN,
    bulk_payment,
    payment,
)


def test_sample_request_moves_money_and_stores_payments(client: TestClient, db: Engine) -> None:
    response = pay(client, SAMPLE_REQUEST)

    assert response.status_code == 201
    assert read_balances(db) == {PINECREST: 3_674_875, LOPEZ: 170_075, NAIR: 1_405_050}
    with db.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT payer.uuid AS payer, payee.uuid AS payee, amount_cents, description "
                "FROM payments "
                "JOIN firms payer ON payer.id = payer_firm_id "
                "JOIN firms payee ON payee.id = payee_firm_id ORDER BY position"
            )
        ).all()
    assert [tuple(row) for row in stored] == [
        (PINECREST, NAIR, 625_000, "Overflow returns, August 2026"),
        (PINECREST, NAIR, 580_050, "Amended returns, August 2026"),
        (PINECREST, LOPEZ, 120_075, "Bookkeeping cleanup, 3 clients"),
    ]


def test_response_describes_created_payments_in_request_order(
    client: TestClient, db: Engine
) -> None:
    body = pay(client, SAMPLE_REQUEST).json()

    with db.connect() as connection:
        ids = connection.execute(text("SELECT id FROM payments ORDER BY position")).scalars().all()
        bulk_payment_id = connection.execute(text("SELECT id FROM bulk_payments")).scalar_one()
    assert body.pop("created_at")
    assert body == {
        "id": bulk_payment_id,
        "payer_firm_uuid": PINECREST,
        "total_amount": "13251.25",
        "payments": [
            {"id": ids[0], **SAMPLE_REQUEST["payments"][0], "amount": "6250.00"},
            {"id": ids[1], **SAMPLE_REQUEST["payments"][1], "amount": "5800.50"},
            {"id": ids[2], **SAMPLE_REQUEST["payments"][2], "amount": "1200.75"},
        ],
    }


def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
    request = bulk_payment(PINECREST, *[payment(NAIR, "0.01", str(i)) for i in range(1000)])

    response = pay(client, request)

    assert response.status_code == 201
    assert [p["description"] for p in response.json()["payments"]] == [str(i) for i in range(1000)]
    assert read_balances(db)[NAIR] == BALANCES[NAIR] + 1000


def test_request_for_the_whole_balance_is_applied(client: TestClient, db: Engine) -> None:
    request = bulk_payment(LOPEZ, payment(NAIR, "200"), payment(PINECREST, "300"))

    response = pay(client, request)

    assert response.status_code == 201
    assert read_balances(db)[LOPEZ] == 0


@pytest.mark.parametrize(
    ("request_body", "error_code"),
    [
        pytest.param(
            bulk_payment(LOPEZ, payment(NAIR, "500"), payment(PINECREST, "0.01")),
            "insufficient_funds",
            id="one-cent-short",
        ),
        pytest.param(
            bulk_payment(PINECREST, payment(NAIR, "1"), payment(UNKNOWN, "1")),
            "unknown_firm",
            id="unknown-payee",
        ),
        pytest.param(
            bulk_payment(PINECREST, payment(NAIR, "1"), payment(PINECREST, "1")),
            "self_payment",
            id="self-payment",
        ),
        pytest.param(
            bulk_payment(PINECREST, payment(NAIR, "1"), payment(LOPEZ, "-1")),
            "invalid_request",
            id="malformed",
        ),
    ],
)
def test_denied_request_changes_nothing(
    client: TestClient, db: Engine, request_body: dict[str, Any], error_code: str
) -> None:
    response = pay(client, request_body)

    assert response.status_code == 422
    assert response.json()["error_code"] == error_code
    assert read_balances(db) == BALANCES
    assert count_rows(db, "payments") == 0
    assert count_rows(db, "bulk_payments") == 0


def test_failure_after_first_write_rolls_everything_back(settings: Settings, db: Engine) -> None:
    # The insert into payments comes last, after the balances have been changed.
    with db.begin() as connection:
        connection.execute(
            text("ALTER TABLE payments ADD CONSTRAINT test_failure CHECK (amount_cents <> 120075)")
        )
    try:
        with TestClient(create_app(settings), raise_server_exceptions=False) as client:
            response = pay(client, SAMPLE_REQUEST)
    finally:
        with db.begin() as connection:
            connection.execute(text("ALTER TABLE payments DROP CONSTRAINT test_failure"))

    assert response.status_code == 500
    assert read_balances(db) == BALANCES
    assert count_rows(db, "payments") == 0
    assert count_rows(db, "bulk_payments") == 0


def test_created_at_is_the_time_of_the_transfer_not_of_the_wait(
    client: TestClient, db: Engine
) -> None:
    with ThreadPoolExecutor(1) as executor:
        with db.begin() as other_transaction:
            other_transaction.execute(text("SELECT id FROM firms FOR UPDATE"))
            future = executor.submit(pay, client, SAMPLE_REQUEST)
            wait_for_blocked_queries(db, 1)
            released_at = other_transaction.execute(text("SELECT clock_timestamp()")).scalar_one()
        response = future.result()

    assert datetime.fromisoformat(response.json()["created_at"]) > released_at


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": ""}, {"X-API-Key": "unknown"}])
def test_request_without_valid_api_key_returns_401(
    client: TestClient, db: Engine, headers: dict[str, str]
) -> None:
    response = client.post("/bulk-payments", json=SAMPLE_REQUEST, headers=headers)

    assert response.status_code == 401
    assert response.json()["error_code"] == "invalid_api_key"
    assert response.headers["www-authenticate"] == "APIKey"
    assert read_balances(db) == BALANCES


def test_stranger_learns_nothing_about_the_body(client: TestClient) -> None:
    response = client.post("/bulk-payments", json={})

    assert response.status_code == 401


def test_api_key_of_another_firm_returns_403(client: TestClient, db: Engine) -> None:
    response = client.post(
        "/bulk-payments", json=SAMPLE_REQUEST, headers={"X-API-Key": api_key_of(LOPEZ)}
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "payer_is_not_caller"
    assert read_balances(db) == BALANCES


def test_locked_firm_returns_503_and_changes_nothing(
    database_url: str, db: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings.model_validate({"database_url": database_url, "db_lock_timeout_ms": 100})

    with TestClient(create_app(settings)) as client, db.begin() as other_transaction:
        other_transaction.execute(
            text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": LOPEZ}
        )
        with caplog.at_level(logging.INFO, logger="tax_dom"):
            response = pay(client, SAMPLE_REQUEST)

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_busy"
    assert read_balances(db) == BALANCES
    # The statement lists every firm of the request: it must not flood the log.
    assert "LockNotAvailable" in caplog.text
    assert "SELECT" not in caplog.text


def test_connection_lost_during_payment_returns_503_and_logs_the_payer(
    client: TestClient, db: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        caplog.at_level(logging.INFO, logger="tax_dom"),
        ThreadPoolExecutor(1) as executor,
        db.begin() as other_transaction,
    ):
        other_transaction.execute(text("SELECT id FROM firms FOR UPDATE"))
        future = executor.submit(pay, client, SAMPLE_REQUEST)
        # The API key is already checked: the request waits for the locks of the payment.
        wait_for_blocked_queries(db, 1)
        other_transaction.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        )
        response = future.result()

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_unavailable"
    assert f"bulk payment failed payer={PINECREST}" in caplog.text
    assert read_balances(db) == BALANCES


def test_unreachable_database_returns_503() -> None:
    settings = Settings.model_validate(
        {"database_url": "postgresql+psycopg://user:s3cret@127.0.0.1:1/app"}
    )

    with TestClient(create_app(settings)) as client:
        response = pay(client, SAMPLE_REQUEST)

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_unavailable"


def test_more_requests_than_connections_do_not_stall_the_pool(
    database_url: str, db: Engine
) -> None:
    settings = Settings.model_validate(
        {"database_url": database_url, "db_pool_size": 2, "db_pool_timeout_seconds": 2}
    )
    request = bulk_payment(PINECREST, payment(NAIR, "1"))

    with TestClient(create_app(settings)) as client, ThreadPoolExecutor(20) as executor:
        futures = [executor.submit(pay, client, request) for _ in range(60)]
        responses = [future.result() for future in futures]

    assert {response.status_code for response in responses} == {201}
    assert read_balances(db)[PINECREST] == BALANCES[PINECREST] - 60 * 100
