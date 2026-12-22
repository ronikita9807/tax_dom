"""Rules that decide whether a bulk payment is applied and how it moves money."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.money import format_amount
from tax_dom.shared.exceptions import RequestDeniedError


class DenialReason(StrEnum):
    SELF_PAYMENT = "self_payment"
    UNKNOWN_FIRM = "unknown_firm"
    INSUFFICIENT_FUNDS = "insufficient_funds"


@dataclass(frozen=True, slots=True)
class Firm:
    id: int
    uuid: UUID
    balance_cents: int


@dataclass(frozen=True, slots=True)
class Settlement:
    """Money movement of an accepted request: the debit equals the sum of the credits."""

    payer: Firm
    payee_ids: Mapping[UUID, int]
    total_cents: int
    credits_cents: Mapping[UUID, int]


@dataclass(frozen=True, slots=True)
class Payment:
    id: int
    payee_firm_uuid: UUID
    amount_cents: int
    description: str


@dataclass(frozen=True, slots=True)
class BulkPayment:
    """An applied request; payments keep the order of the request."""

    id: int
    created_at: datetime
    payer_firm_uuid: UUID
    total_cents: int
    payments: tuple[Payment, ...]


def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settlement:
    """Accept the request as a whole or raise ``RequestDeniedError``.

    ``firms`` are the firms of the request that exist. Their rows must be locked by the caller:
    a balance read without a lock may already be spent by another request.
    """
    credits_cents: Counter[UUID] = Counter()
    for payment in command.payments:
        credits_cents[payment.payee_firm_uuid] += payment.amount_cents

    payer_uuid = command.payer_firm_uuid
    if payer_uuid in credits_cents:
        raise RequestDeniedError(
            error_code=DenialReason.SELF_PAYMENT, message="A firm cannot pay itself."
        )

    firms_by_uuid = {firm.uuid: firm for firm in firms}
    unknown = [uuid for uuid in (payer_uuid, *credits_cents) if uuid not in firms_by_uuid]
    if unknown:
        raise RequestDeniedError(
            error_code=DenialReason.UNKNOWN_FIRM,
            message="Some firms of the request do not exist.",
            details={"firm_uuids": [str(uuid) for uuid in unknown]},
        )

    payer = firms_by_uuid[payer_uuid]
    total_cents = command.total_cents
    if payer.balance_cents < total_cents:
        # The balance itself is left out: error bodies tend to end up in third-party logs.
        raise RequestDeniedError(
            error_code=DenialReason.INSUFFICIENT_FUNDS,
            message="The balance does not cover all payments of the request.",
            details={"required_amount": format_amount(total_cents)},
        )
    return Settlement(
        payer=payer,
        payee_ids={uuid: firms_by_uuid[uuid].id for uuid in credits_cents},
        total_cents=total_cents,
        credits_cents=credits_cents,
    )
