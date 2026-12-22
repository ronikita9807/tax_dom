import logging
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Idempotency, hash_request, replay, settle
from tax_dom.payments.dto import BulkPaymentDTO
from tax_dom.payments.money import format_amount
from tax_dom.payments.ports import PaymentsRepository, TransactionManager
from tax_dom.shared.exceptions import PermissionDeniedError, RequestDeniedError

logger = logging.getLogger(__name__)


class BulkPaymentsService:
    def __init__(self, repository: PaymentsRepository, transactions: TransactionManager) -> None:
        self._repository = repository
        self._transactions = transactions

    def create(
        self,
        command: CreateBulkPaymentCommand,
        *,
        caller_firm_uuid: UUID,
        idempotency_key: str | None = None,
    ) -> BulkPaymentDTO:
        """Apply all payments in one transaction.

        Raise ``PermissionDeniedError`` if the caller is not the payer and ``RequestDeniedError``
        if the request breaks a payment rule. A repeat with the same idempotency key returns the
        result of the first request and moves no money.
        """
        outcome = "failed"
        try:
            if caller_firm_uuid != command.payer_firm_uuid:
                raise PermissionDeniedError(
                    error_code="payer_is_not_caller",
                    message="A firm can only pay from its own balance.",
                )
            idempotency = (
                Idempotency(idempotency_key, hash_request(command))
                if idempotency_key is not None
                else None
            )
            with self._transactions.begin():
                bulk_payment, is_repeated = self._apply_once(command, idempotency)
            # Set after the block: only now is the transaction committed.
            outcome = f"{'repeated' if is_repeated else 'applied'} id={bulk_payment.id}"
        except RequestDeniedError as error:
            outcome = f"denied error_code={error.error_code}"
            raise
        except PermissionDeniedError as error:
            outcome = f"denied error_code={error.error_code} caller={caller_firm_uuid}"
            raise
        finally:
            # Failures too: if the outcome is unknown, the log must tell whose payment it was.
            self._log_outcome(command, outcome)
        return BulkPaymentDTO.from_domain(bulk_payment)

    def _apply_once(
        self, command: CreateBulkPaymentCommand, idempotency: Idempotency | None
    ) -> tuple[BulkPayment, bool]:
        """Return the bulk payment and whether it had been applied before."""
        firms = self._repository.lock_firms(
            {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
        )
        # Before the rules: the first request may have spent the money that they check.
        if idempotency is not None:
            applied = self._repository.find_applied(command.payer_firm_uuid, idempotency.key)
            if applied is not None:
                return replay(applied, idempotency), True
        settlement = settle(command, firms)
        return self._repository.apply(command, settlement, idempotency), False

    @staticmethod
    def _log_outcome(command: CreateBulkPaymentCommand, outcome: str) -> None:
        logger.info(
            "bulk payment %s payer=%s payments=%d total=%s",
            outcome,
            command.payer_firm_uuid,
            len(command.payments),
            format_amount(command.total_cents),
        )
