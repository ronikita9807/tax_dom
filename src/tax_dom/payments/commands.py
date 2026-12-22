from collections.abc import Sized
from typing import Annotated
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    WithJsonSchema,
)

from tax_dom.payments.money import AMOUNT_PATTERN, parse_amount

# Not in the brief: keeps the locks on other firms short.
MAX_PAYMENTS = 1000
MAX_DESCRIPTION_LENGTH = 1000


def _without_nul(value: str) -> str:
    """Reject the one character that JSON can express but PostgreSQL cannot store."""
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    return value


def _within_payment_limit(value: object) -> object:
    """Check the length before the items: otherwise every invalid item is reported.

    A small body with a long list of invalid items would then produce a huge response.
    """
    if isinstance(value, Sized) and len(value) > MAX_PAYMENTS:
        raise ValueError(f"must contain at most {MAX_PAYMENTS} payments")
    return value


class PaymentCommand(BaseModel):
    """One payment to one firm."""

    model_config = ConfigDict(frozen=True)

    # Parsed to cents once, here; the schema still documents the string the client sends.
    amount_cents: Annotated[
        int,
        BeforeValidator(parse_amount),
        WithJsonSchema(
            {
                "type": "string",
                "pattern": AMOUNT_PATTERN,
                "description": "Positive amount in US dollars with at most 2 decimal places.",
            }
        ),
    ] = Field(alias="amount")
    payee_firm_uuid: UUID
    description: Annotated[
        str, Field(max_length=MAX_DESCRIPTION_LENGTH), AfterValidator(_without_nul)
    ]


class CreateBulkPaymentCommand(BaseModel):
    """Request body: payments of a single firm that are applied together or not at all."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "example": {
                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
                "payments": [
                    {
                        "amount": "1200.75",
                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
                        "description": "Bookkeeping cleanup, 3 clients",
                    }
                ],
            }
        },
    )

    payer_firm_uuid: UUID
    payments: Annotated[
        tuple[PaymentCommand, ...],
        Field(min_length=1, max_length=MAX_PAYMENTS),
        BeforeValidator(_within_payment_limit),
    ]

    @property
    def total_cents(self) -> int:
        return sum(payment.amount_cents for payment in self.payments)
