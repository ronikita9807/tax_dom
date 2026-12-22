from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from tax_dom.payments.commands import CreateBulkPaymentCommand

PAYER = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
PAYEE = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"


# Any: these are raw JSON bodies, invalid ones included.
def body(count: int = 1, **payment: Any) -> dict[str, Any]:
    item = {"amount": "10", "payee_firm_uuid": PAYEE, "description": "Referral fee"} | payment
    return {"payer_firm_uuid": PAYER, "payments": [item] * count}


def test_uuid_spelling_does_not_matter() -> None:
    command = CreateBulkPaymentCommand.model_validate(body(payee_firm_uuid=PAYEE.upper()))

    assert command.payments[0].payee_firm_uuid == UUID(PAYEE)


def test_unknown_fields_are_ignored() -> None:
    command = CreateBulkPaymentCommand.model_validate(body(note="x") | {"source": "app"})

    assert command == CreateBulkPaymentCommand.model_validate(body())


@pytest.mark.parametrize("count", [1, 1000])
def test_number_of_payments_within_limit_is_accepted(count: int) -> None:
    command = CreateBulkPaymentCommand.model_validate(body(count))

    assert len(command.payments) == count


@pytest.mark.parametrize("count", [0, 1001])
def test_number_of_payments_outside_limit_is_rejected(count: int) -> None:
    with pytest.raises(ValidationError):
        CreateBulkPaymentCommand.model_validate(body(count))


@pytest.mark.parametrize("description", ["", "x" * 1000, "Déclaration 📄"])
def test_storable_description_is_kept_as_is(description: str) -> None:
    command = CreateBulkPaymentCommand.model_validate(body(description=description))

    assert command.payments[0].description == description


@pytest.mark.parametrize("description", ["x" * 1001, "a\x00b", "\ud800", None, 5])
def test_description_that_cannot_be_stored_is_rejected(description: object) -> None:
    with pytest.raises(ValidationError):
        CreateBulkPaymentCommand.model_validate(body(description=description))


def test_invalid_amount_is_reported_under_its_json_name() -> None:
    with pytest.raises(ValidationError) as error:
        CreateBulkPaymentCommand.model_validate(body(amount=10))

    assert error.value.errors()[0]["loc"] == ("payments", 0, "amount")


def test_schema_example_is_valid_and_amount_is_documented_as_string() -> None:
    schema = CreateBulkPaymentCommand.model_json_schema()

    CreateBulkPaymentCommand.model_validate(schema["example"])
    assert schema["$defs"]["PaymentCommand"]["properties"]["amount"]["type"] == "string"


def test_oversized_list_is_rejected_before_its_items_are_validated() -> None:
    with pytest.raises(ValidationError) as error:
        CreateBulkPaymentCommand.model_validate({"payer_firm_uuid": PAYER, "payments": [{}] * 1001})

    # One error for the list: reporting every item would turn a small body into a huge response.
    assert [e["loc"] for e in error.value.errors()] == [("payments",)]
