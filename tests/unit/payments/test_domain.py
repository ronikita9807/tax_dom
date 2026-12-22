from uuid import UUID

import pytest

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import Firm, settle
from tax_dom.shared.exceptions import RequestDeniedError

PINECREST = Firm(1, UUID("3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"), 5_000_000)
LOPEZ = Firm(2, UUID("8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"), 50_000)
NAIR = Firm(3, UUID("e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"), 200_000)
FIRMS = (PINECREST, LOPEZ, NAIR)


def command(payer: Firm, *payments: tuple[Firm, str]) -> CreateBulkPaymentCommand:
    return CreateBulkPaymentCommand.model_validate(
        {
            "payer_firm_uuid": payer.uuid,
            "payments": [
                {"amount": amount, "payee_firm_uuid": payee.uuid, "description": ""}
                for payee, amount in payments
            ],
        }
    )


def test_sample_request_adds_up_payments_to_the_same_payee() -> None:
    request = command(PINECREST, (NAIR, "6250"), (NAIR, "5800.5"), (LOPEZ, "1200.75"))

    settlement = settle(request, FIRMS)

    assert settlement.payer == PINECREST
    assert settlement.total_cents == 1_325_125
    assert settlement.credits_cents == {NAIR.uuid: 1_205_050, LOPEZ.uuid: 120_075}


def test_total_equal_to_balance_is_accepted() -> None:
    settlement = settle(command(LOPEZ, (NAIR, "200"), (PINECREST, "300")), FIRMS)

    assert settlement.total_cents == LOPEZ.balance_cents


def test_total_one_cent_above_balance_is_denied_without_revealing_balance() -> None:
    with pytest.raises(RequestDeniedError) as error:
        settle(command(LOPEZ, (NAIR, "200"), (PINECREST, "300.01")), FIRMS)

    assert error.value.error_code == "insufficient_funds"
    assert error.value.details == {"required_amount": "500.01"}


def test_all_unknown_firms_are_reported_once() -> None:
    request = command(PINECREST, (NAIR, "1"), (LOPEZ, "1"), (NAIR, "1"))

    with pytest.raises(RequestDeniedError) as error:
        settle(request, [PINECREST])

    assert error.value.error_code == "unknown_firm"
    assert error.value.details == {"firm_uuids": [str(NAIR.uuid), str(LOPEZ.uuid)]}


def test_unknown_payer_is_denied() -> None:
    with pytest.raises(RequestDeniedError) as error:
        settle(command(PINECREST, (NAIR, "1")), [NAIR])

    assert error.value.details == {"firm_uuids": [str(PINECREST.uuid)]}


def test_payment_to_itself_is_denied() -> None:
    with pytest.raises(RequestDeniedError) as error:
        settle(command(PINECREST, (NAIR, "1"), (PINECREST, "1")), FIRMS)

    assert error.value.error_code == "self_payment"
