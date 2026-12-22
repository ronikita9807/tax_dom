from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from tax_dom.payments.domain import BulkPayment
from tax_dom.payments.money import format_amount

DollarAmount = Annotated[str, Field(description="US dollars with 2 decimal places.")]


class PaymentDTO(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    payee_firm_uuid: UUID
    amount: DollarAmount
    description: str


class BulkPaymentDTO(BaseModel):
    """An applied bulk payment; payments are in the order of the request."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "example": {
                "id": 1,
                "created_at": "2026-08-31T12:00:00Z",
                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
                "total_amount": "1200.75",
                "payments": [
                    {
                        "id": 1,
                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
                        "amount": "1200.75",
                        "description": "Bookkeeping cleanup, 3 clients",
                    }
                ],
            }
        },
    )

    id: int
    created_at: datetime
    payer_firm_uuid: UUID
    total_amount: DollarAmount
    payments: tuple[PaymentDTO, ...]

    @classmethod
    def from_domain(cls, bulk_payment: BulkPayment) -> Self:
        return cls(
            id=bulk_payment.id,
            created_at=bulk_payment.created_at,
            payer_firm_uuid=bulk_payment.payer_firm_uuid,
            total_amount=format_amount(bulk_payment.total_cents),
            payments=tuple(
                PaymentDTO(
                    id=payment.id,
                    payee_firm_uuid=payment.payee_firm_uuid,
                    amount=format_amount(payment.amount_cents),
                    description=payment.description,
                )
                for payment in bulk_payment.payments
            ),
        )
