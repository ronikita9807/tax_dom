"""The constraints are the last line of defence, and autogenerate does not compare CHECKs."""

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

PAYER_UUID = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
PAYEE_UUID = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
# Explicit ids do not advance the identity sequence: stay clear of the generated ones.
BULK_PAYMENT_ID = 1_000_000


@pytest.fixture
def rows(connection: Connection) -> Connection:
    """Two firms (1 pays, 2 receives) and one applied bulk payment with an idempotency key."""
    connection.execute(
        text(
            "INSERT INTO firms (id, name, balance_cents, uuid) "
            "VALUES (1, 'Payer', 1000, :payer), (2, 'Payee', 0, :payee)"
        ),
        {"payer": PAYER_UUID, "payee": PAYEE_UUID},
    )
    connection.execute(
        text(
            "INSERT INTO bulk_payments "
            "(id, payer_firm_id, total_cents, idempotency_key, request_hash) "
            "VALUES (:id, 1, 100, 'key', repeat('a', 64))"
        ),
        {"id": BULK_PAYMENT_ID},
    )
    connection.execute(
        text(
            "INSERT INTO payments (bulk_payment_id, position, payer_firm_id, payee_firm_id, "
            "amount_cents, description) VALUES (:id, 0, 1, 2, 100, '')"
        ),
        {"id": BULK_PAYMENT_ID},
    )
    return connection


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        (
            "UPDATE firms SET balance_cents = -1 WHERE id = 1",
            "ck_firms_balance_not_negative",
        ),
        ("UPDATE firms SET uuid = upper(uuid) WHERE id = 1", "ck_firms_uuid_canonical"),
        (
            "UPDATE firms SET uuid = (SELECT uuid FROM firms WHERE id = 2) WHERE id = 1",
            "uq_firms_uuid",
        ),
        ("UPDATE bulk_payments SET total_cents = 0", "ck_bulk_payments_total_positive"),
        (
            "UPDATE bulk_payments SET request_hash = NULL",
            "ck_bulk_payments_key_with_request_hash",
        ),
        (
            "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
            "VALUES (1, 100, 'key', repeat('b', 64))",
            "uq_bulk_payments_payer_firm_id_idempotency_key",
        ),
        (
            "UPDATE bulk_payments SET idempotency_key = ''",
            "ck_bulk_payments_idempotency_key_length",
        ),
        (
            "UPDATE bulk_payments SET idempotency_key = repeat('k', 256)",
            "ck_bulk_payments_idempotency_key_length",
        ),
        (
            "UPDATE bulk_payments SET request_hash = 'junk'",
            "ck_bulk_payments_request_hash_is_sha256",
        ),
        (
            "UPDATE payments SET payer_firm_id = 2, payee_firm_id = 1",
            "fk_payments_bulk_payment_id_payer_firm_id_bulk_payments",
        ),
        ("UPDATE payments SET amount_cents = 0", "ck_payments_amount_positive"),
        ("UPDATE payments SET payee_firm_id = 1", "ck_payments_payer_is_not_payee"),
        ("UPDATE payments SET position = -1", "ck_payments_position_not_negative"),
        ("UPDATE payments SET payee_firm_id = 999", "fk_payments_payee_firm_id_firms"),
        (
            "INSERT INTO payments (bulk_payment_id, position, payer_firm_id, payee_firm_id, "
            "amount_cents, description) "
            "SELECT bulk_payment_id, position, 1, 2, 5, '' FROM payments",
            "uq_payments_bulk_payment_id_position",
        ),
        (
            "INSERT INTO api_keys (firm_id, key_hash) VALUES (1, 'plain-key')",
            "ck_api_keys_key_hash_is_sha256",
        ),
    ],
)
def test_broken_invariant_is_rejected_by_database(
    rows: Connection, statement: str, constraint: str
) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        rows.execute(text(statement))


def test_same_idempotency_key_of_another_firm_is_accepted(rows: Connection) -> None:
    rows.execute(
        text(
            "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
            "VALUES (2, 100, 'key', repeat('a', 64))"
        )
    )


def test_repeated_requests_without_idempotency_key_are_accepted(rows: Connection) -> None:
    rows.execute(
        text("INSERT INTO bulk_payments (payer_firm_id, total_cents) VALUES (1, 100), (1, 100)")
    )


def test_balance_above_32_bits_is_stored(rows: Connection) -> None:
    rows.execute(text("UPDATE firms SET balance_cents = 5000000000 WHERE id = 1"))

    balance = rows.execute(text("SELECT balance_cents FROM firms WHERE id = 1")).scalar_one()
    assert balance == 5_000_000_000
