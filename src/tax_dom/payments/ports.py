from collections.abc import Collection
from contextlib import AbstractContextManager
from typing import Protocol
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Firm, Settlement


class PaymentsRepository(Protocol):
    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        """Return the existing firms, locked until the end of the transaction.

        Locks are always taken in the order of firm ids: requests that share firms then wait
        for each other instead of deadlocking.
        """
        ...

    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
        """Move the money and store the payments; the firms must be locked."""
        ...


class TransactionManager(Protocol):
    def begin(self) -> AbstractContextManager[object]:
        """Commit when the block succeeds, roll back when it raises."""
        ...
