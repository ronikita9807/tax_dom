from collections.abc import Collection
from contextlib import AbstractContextManager
from typing import Protocol
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import (
    AppliedRequest,
    BulkPayment,
    Firm,
    Idempotency,
    Settlement,
)


class PaymentsRepository(Protocol):
    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        """Return the existing firms, locked until the end of the transaction.

        Locks are always taken in the order of firm ids: requests that share firms then wait
        for each other instead of deadlocking.
        """
        ...

    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
        """Return the request that the payer already made with this key.

        The payer must be locked: otherwise a parallel duplicate may be about to commit.
        """
        ...

    def apply(
        self,
        command: CreateBulkPaymentCommand,
        settlement: Settlement,
        idempotency: Idempotency | None,
    ) -> BulkPayment:
        """Move the money and store the payments; the firms must be locked."""
        ...


class TransactionManager(Protocol):
    def begin(self) -> AbstractContextManager[object]:
        """Commit when the block succeeds, roll back when it raises."""
        ...
