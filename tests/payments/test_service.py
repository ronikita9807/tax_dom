import logging
from collections.abc import Collection
from uuid import UUID

import pytest

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import Firm
from tax_dom.payments.service import BulkPaymentsService
from tax_dom.shared.exceptions import PermissionDeniedError, RequestDeniedError
from tests.payments.fakes import FakePaymentsRepository, FakeTransactionManager
from tests.payments.sample import LOPEZ, NAIR, bulk_payment, payment

FIRMS = (Firm(1, UUID(LOPEZ), 50_000), Firm(2, UUID(NAIR), 0))


def test_accepted_request_is_committed_and_logged_without_descriptions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    command = CreateBulkPaymentCommand.model_validate(
        bulk_payment(LOPEZ, payment(NAIR, "500", "client John Doe"))
    )

    with caplog.at_level(logging.INFO):
        result = BulkPaymentsService(repository, transactions).create(
            command, caller_firm_uuid=UUID(LOPEZ)
        )

    assert result.total_amount == "500.00"
    assert transactions.outcome == "committed"
    assert caplog.messages == [f"bulk payment applied id=1 payer={LOPEZ} payments=1 total=500.00"]


def test_denied_request_is_rolled_back_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500.01")))

    with caplog.at_level(logging.INFO), pytest.raises(RequestDeniedError):
        BulkPaymentsService(repository, transactions).create(command, caller_firm_uuid=UUID(LOPEZ))

    assert repository.applied == []
    assert transactions.outcome == "rolled back"
    assert caplog.messages == [
        f"bulk payment denied error_code=insufficient_funds payer={LOPEZ} payments=1 total=500.01"
    ]


def test_unexpected_failure_is_logged_with_payer_and_total(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BrokenRepository(FakePaymentsRepository):
        def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
            raise ConnectionError

    transactions = FakeTransactionManager()
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500")))

    with caplog.at_level(logging.INFO), pytest.raises(ConnectionError):
        BulkPaymentsService(BrokenRepository(FIRMS, transactions), transactions).create(
            command, caller_firm_uuid=UUID(LOPEZ)
        )

    assert caplog.messages == [f"bulk payment failed payer={LOPEZ} payments=1 total=500.00"]


def test_payment_from_another_firm_is_denied_before_locking(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "1")))

    with caplog.at_level(logging.INFO), pytest.raises(PermissionDeniedError):
        BulkPaymentsService(repository, transactions).create(command, caller_firm_uuid=UUID(NAIR))

    assert transactions.outcome is None
    assert caplog.messages == [
        f"bulk payment denied error_code=payer_is_not_caller caller={NAIR} "
        f"payer={LOPEZ} payments=1 total=1.00"
    ]


def test_repeated_request_is_logged_as_repeated(caplog: pytest.LogCaptureFixture) -> None:
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    service = BulkPaymentsService(repository, transactions)
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "1")))
    first = service.create(command, caller_firm_uuid=UUID(LOPEZ), idempotency_key="key")

    with caplog.at_level(logging.INFO):
        second = service.create(command, caller_firm_uuid=UUID(LOPEZ), idempotency_key="key")

    assert second == first
    assert len(repository.applied) == 1
    assert caplog.messages == [f"bulk payment repeated id=1 payer={LOPEZ} payments=1 total=1.00"]


def test_empty_idempotency_key_is_not_treated_as_missing() -> None:
    """The API rejects it; silently dropping the protection here would be the worst outcome."""
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    service = BulkPaymentsService(repository, transactions)
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "1")))

    for _ in range(2):
        service.create(command, caller_firm_uuid=UUID(LOPEZ), idempotency_key="")

    assert len(repository.applied) == 1
