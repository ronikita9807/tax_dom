from collections.abc import Collection, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement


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

    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        assert self._transactions.outcome == "active", "locks need an open transaction"
        return [firm for firm in self._firms if firm.uuid in uuids]

    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
        assert self._transactions.outcome == "active", "writes need an open transaction"
        self.applied.append(settlement)
        return BulkPayment(
            id=len(self.applied),
            created_at=datetime(2026, 8, 31, tzinfo=UTC),
            payer_firm_uuid=command.payer_firm_uuid,
            total_cents=settlement.total_cents,
            payments=tuple(
                Payment(position, p.payee_firm_uuid, p.amount_cents, p.description)
                for position, p in enumerate(command.payments, start=1)
            ),
        )
