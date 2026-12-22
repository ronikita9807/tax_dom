from typing import Any

import pytest

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import hash_request
from tests.sample import LOPEZ, NAIR, PINECREST, bulk_payment, payment

REQUEST = bulk_payment(LOPEZ, payment(NAIR, "300", "a"), payment(PINECREST, "200", "b"))


def _hash(request: dict[str, Any]) -> str:
    return hash_request(CreateBulkPaymentCommand.model_validate(request))


def test_request_hash_ignores_spelling() -> None:
    respelled = bulk_payment(
        LOPEZ.upper(), payment(NAIR, "300.00", "a"), payment(PINECREST, "200.0", "b")
    )

    assert _hash(respelled | {"note": "ignored"}) == _hash(REQUEST)


@pytest.mark.parametrize(
    "other",
    [
        bulk_payment(NAIR, payment(LOPEZ, "300", "a"), payment(PINECREST, "200", "b")),
        bulk_payment(LOPEZ, payment(NAIR, "300.01", "a"), payment(PINECREST, "200", "b")),
        bulk_payment(LOPEZ, payment(NAIR, "300", "A"), payment(PINECREST, "200", "b")),
        bulk_payment(LOPEZ, payment(PINECREST, "200", "b"), payment(NAIR, "300", "a")),
        bulk_payment(LOPEZ, payment(NAIR, "300", "a")),
    ],
    ids=["payer", "amount", "description", "order", "count"],
)
def test_request_hash_depends_on_every_field(other: dict[str, Any]) -> None:
    assert _hash(other) != _hash(REQUEST)


def test_request_hash_format_is_stable() -> None:
    """Hashes are stored: if this fails, keys of earlier requests stop working."""
    assert _hash(REQUEST) == ("58f5a7097b116ce1755e7c9da058c5c07180e34d7e239791f5ca763a8d5c5d79")
