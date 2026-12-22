from collections.abc import Collection, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import (
    AppliedRequest,
    BulkPayment,
    Firm,
    Idempotency,
    Payment,
    Settlement,
)


class FakeTransactionManager:
    def __init__(self) -> None:
        self.outcome: str | None = None

    @contextmanager
    def begin(self) -> Generator[None]:
        self.outcome = "active"
        try:
            yield
        except BaseException:
            self.outcome = "rolled back"
            raise
        self.outcome = "committed"


class FakePaymentsRepository:
    def __init__(self, firms: Collection[Firm], transactions: FakeTransactionManager) -> None:
        self._firms = firms
        self._transactions = transactions
        self.applied: list[Settlement] = []
        self._by_key: dict[tuple[UUID, str], AppliedRequest] = {}

    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        assert self._transactions.outcome == "active", "locks need an open transaction"
        return [firm for firm in self._firms if firm.uuid in uuids]

    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
        assert self._transactions.outcome == "active", "the payer must be locked"
        return self._by_key.get((payer_uuid, idempotency_key))

    def apply(
        self,
        command: CreateBulkPaymentCommand,
        settlement: Settlement,
        idempotency: Idempotency | None,
    ) -> BulkPayment:
        assert self._transactions.outcome == "active", "writes need an open transaction"
        self.applied.append(settlement)
        bulk_payment = BulkPayment(
            id=len(self.applied),
            created_at=datetime(2026, 8, 31, tzinfo=UTC),
            payer_firm_uuid=command.payer_firm_uuid,
            total_cents=settlement.total_cents,
            payments=tuple(
                Payment(position, p.payee_firm_uuid, p.amount_cents, p.description)
                for position, p in enumerate(command.payments, start=1)
            ),
        )
        if idempotency is not None:
            self._by_key[command.payer_firm_uuid, idempotency.key] = AppliedRequest(
                idempotency.request_hash, bulk_payment
            )
        return bulk_payment
