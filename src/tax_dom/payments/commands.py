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


def _storable_text(value: str) -> str:
    """Reject what JSON can express but PostgreSQL cannot store."""
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    try:
        value.encode()
    except UnicodeEncodeError:
        raise ValueError("must be valid Unicode text") from None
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
        str, Field(max_length=MAX_DESCRIPTION_LENGTH), AfterValidator(_storable_text)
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
    payments: Annotated[tuple[PaymentCommand, ...], Field(min_length=1, max_length=MAX_PAYMENTS)]
