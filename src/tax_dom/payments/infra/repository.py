from collections.abc import Collection
from uuid import UUID

from sqlalchemy import BigInteger, Integer, column, insert, select, update, values
from sqlalchemy.orm import Session

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import (
    AppliedRequest,
    BulkPayment,
    Firm,
    Idempotency,
    Payment,
    Settlement,
)
from tax_dom.payments.infra.orm import BulkPaymentRow, FirmRow, PaymentRow


class PostgreSQLPaymentsRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        # ORDER BY is what prevents deadlocks: PostgreSQL locks the rows in the sorted order.
        rows = self._session.execute(
            select(FirmRow.id, FirmRow.uuid, FirmRow.balance_cents)
            .where(FirmRow.uuid.in_([str(uuid) for uuid in uuids]))
            .order_by(FirmRow.id)
            .with_for_update()
        )
        return [
            Firm(id=row.id, uuid=UUID(row.uuid), balance_cents=row.balance_cents) for row in rows
        ]

    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
        row = self._session.execute(
            select(
                BulkPaymentRow.id,
                BulkPaymentRow.created_at,
                BulkPaymentRow.total_cents,
                BulkPaymentRow.request_hash,
            )
            .join(FirmRow, FirmRow.id == BulkPaymentRow.payer_firm_id)
            .where(
                FirmRow.uuid == str(payer_uuid), BulkPaymentRow.idempotency_key == idempotency_key
            )
        ).one_or_none()
        # A CHECK guarantees the hash next to every key; the type cannot express it.
        if row is None or row.request_hash is None:
            return None
        payments = self._session.execute(
            select(PaymentRow.id, FirmRow.uuid, PaymentRow.amount_cents, PaymentRow.description)
            .join(FirmRow, FirmRow.id == PaymentRow.payee_firm_id)
            .where(PaymentRow.bulk_payment_id == row.id)
            .order_by(PaymentRow.position)
        )
        return AppliedRequest(
            request_hash=row.request_hash,
            bulk_payment=BulkPayment(
                id=row.id,
                created_at=row.created_at,
                payer_firm_uuid=payer_uuid,
                total_cents=row.total_cents,
                payments=tuple(
                    Payment(
                        id=payment.id,
                        payee_firm_uuid=UUID(payment.uuid),
                        amount_cents=payment.amount_cents,
                        description=payment.description,
                    )
                    for payment in payments
                ),
            ),
        )

    def apply(
        self,
        command: CreateBulkPaymentCommand,
        settlement: Settlement,
        idempotency: Idempotency | None,
    ) -> BulkPayment:
        self._change_balances(settlement)
        bulk_payment = self._session.execute(
            insert(BulkPaymentRow)
            .values(
                payer_firm_id=settlement.payer.id,
                total_cents=settlement.total_cents,
                idempotency_key=idempotency.key if idempotency else None,
                request_hash=idempotency.request_hash if idempotency else None,
            )
            .returning(BulkPaymentRow.id, BulkPaymentRow.created_at)
        ).one()
        payment_ids = self._insert_payments(command, settlement, bulk_payment.id)
        return BulkPayment(
            id=bulk_payment.id,
            created_at=bulk_payment.created_at,
            payer_firm_uuid=command.payer_firm_uuid,
            total_cents=settlement.total_cents,
            payments=tuple(
                Payment(
                    id=payment_ids[position],
                    payee_firm_uuid=payment.payee_firm_uuid,
                    amount_cents=payment.amount_cents,
                    description=payment.description,
                )
                for position, payment in enumerate(command.payments)
            ),
        )

    def _change_balances(self, settlement: Settlement) -> None:
        changes = [(settlement.payer.id, -settlement.total_cents)] + [
            (settlement.payee_ids[uuid], cents) for uuid, cents in settlement.credits_cents.items()
        ]
        change = values(
            column("firm_id", Integer), column("cents", BigInteger), name="change"
        ).data(changes)
        self._session.execute(
            update(FirmRow)
            .where(FirmRow.id == change.c.firm_id)
            .values(balance_cents=FirmRow.balance_cents + change.c.cents)
            .execution_options(synchronize_session=False)
        )

    def _insert_payments(
        self, command: CreateBulkPaymentCommand, settlement: Settlement, bulk_payment_id: int
    ) -> dict[int, int]:
        """Insert all payments at once and return their ids by position in the request."""
        rows = self._session.execute(
            insert(PaymentRow).returning(PaymentRow.position, PaymentRow.id),
            [
                {
                    "bulk_payment_id": bulk_payment_id,
                    "position": position,
                    "payer_firm_id": settlement.payer.id,
                    "payee_firm_id": settlement.payee_ids[payment.payee_firm_uuid],
                    "amount_cents": payment.amount_cents,
                    "description": payment.description,
                }
                for position, payment in enumerate(command.payments)
            ],
        )
        return {row.position: row.id for row in rows}
