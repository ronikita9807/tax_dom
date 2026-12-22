from collections.abc import Collection
from uuid import UUID

from sqlalchemy import BigInteger, Integer, column, insert, select, update, values
from sqlalchemy.orm import Session

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement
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

    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
        self._change_balances(settlement)
        bulk_payment = self._session.execute(
            insert(BulkPaymentRow)
            .values(payer_firm_id=settlement.payer.id, total_cents=settlement.total_cents)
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
