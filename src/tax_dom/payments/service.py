import logging

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import settle
from tax_dom.payments.dto import BulkPaymentDTO
from tax_dom.payments.money import format_amount
from tax_dom.payments.ports import PaymentsRepository, TransactionManager
from tax_dom.shared.exceptions import RequestDeniedError

logger = logging.getLogger(__name__)


class BulkPaymentsService:
    def __init__(self, repository: PaymentsRepository, transactions: TransactionManager) -> None:
        self._repository = repository
        self._transactions = transactions

    def create(self, command: CreateBulkPaymentCommand) -> BulkPaymentDTO:
        """Apply all payments in one transaction or raise ``RequestDeniedError``."""
        firm_uuids = {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
        outcome = "failed"
        try:
            with self._transactions.begin():
                firms = self._repository.lock_firms(firm_uuids)
                settlement = settle(command, firms)
                bulk_payment = self._repository.apply(command, settlement)
            # Set after the block: only now is the transaction committed.
            outcome = f"applied id={bulk_payment.id}"
        except RequestDeniedError as error:
            outcome = f"denied error_code={error.error_code}"
            raise
        finally:
            # Failures too: if the outcome is unknown, the log must tell whose payment it was.
            self._log_outcome(command, outcome)
        return BulkPaymentDTO.from_domain(bulk_payment)

    @staticmethod
    def _log_outcome(command: CreateBulkPaymentCommand, outcome: str) -> None:
        logger.info(
            "bulk payment %s payer=%s payments=%d total=%s",
            outcome,
            command.payer_firm_uuid,
            len(command.payments),
            format_amount(command.total_cents),
        )
