from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from tax_dom.shared.db import Base


class FirmRow(Base):
    __tablename__ = "firms"
    __table_args__ = (
        CheckConstraint("balance_cents >= 0", name="balance_not_negative"),
        # Requests are looked up by the canonical form, so any other spelling is unreachable.
        CheckConstraint(
            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name="uuid_canonical",
        ),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    balance_cents: Mapped[int] = mapped_column(BigInteger)
    uuid: Mapped[str] = mapped_column(Text, unique=True)


class BulkPaymentRow(Base):
    """One applied request; denied requests are not stored."""

    __tablename__ = "bulk_payments"
    __table_args__ = (
        # NULL keys are distinct, so requests without a key never conflict.
        UniqueConstraint("payer_firm_id", "idempotency_key"),
        # Redundant on its own: the target of the composite foreign key in payments.
        UniqueConstraint("id", "payer_firm_id"),
        CheckConstraint("total_cents > 0", name="total_positive"),
        CheckConstraint(
            "(idempotency_key IS NULL) = (request_hash IS NULL)", name="key_with_request_hash"
        ),
        CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 255", name="idempotency_key_length"
        ),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_is_sha256"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    total_cents: Mapped[int] = mapped_column(BigInteger)
    # Not now(): that is the start of the transaction, before it waited for the locks.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    request_hash: Mapped[str | None] = mapped_column(Text)


class PaymentRow(Base):
    __tablename__ = "payments"
    __table_args__ = (
        # Keeps the order of the request and serves as the index for reading it back.
        UniqueConstraint("bulk_payment_id", "position"),
        # The payer of a payment is always the payer of its request.
        ForeignKeyConstraint(
            ["bulk_payment_id", "payer_firm_id"],
            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
        ),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("payer_firm_id <> payee_firm_id", name="payer_is_not_payee"),
        CheckConstraint("position >= 0", name="position_not_negative"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    bulk_payment_id: Mapped[int]
    position: Mapped[int]
    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    payee_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    description: Mapped[str] = mapped_column(Text)
