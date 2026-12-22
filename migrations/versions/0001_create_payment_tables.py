"""create payment tables

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "firms",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("balance_cents", sa.BigInteger(), nullable=False),
        sa.Column("uuid", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name=op.f("ck_firms_uuid_canonical"),
        ),
        sa.CheckConstraint("balance_cents >= 0", name=op.f("ck_firms_balance_not_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_firms")),
        sa.UniqueConstraint("uuid", name=op.f("uq_firms_uuid")),
    )
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("firm_id", sa.Integer(), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "key_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_api_keys_key_hash_is_sha256")
        ),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name=op.f("fk_api_keys_firm_id_firms")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
    )
    op.create_table(
        "bulk_payments",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
        sa.Column("total_cents", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("request_hash", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(idempotency_key IS NULL) = (request_hash IS NULL)",
            name=op.f("ck_bulk_payments_key_with_request_hash"),
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 255",
            name=op.f("ck_bulk_payments_idempotency_key_length"),
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_bulk_payments_request_hash_is_sha256"),
        ),
        sa.CheckConstraint("total_cents > 0", name=op.f("ck_bulk_payments_total_positive")),
        sa.ForeignKeyConstraint(
            ["payer_firm_id"], ["firms.id"], name=op.f("fk_bulk_payments_payer_firm_id_firms")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_payments")),
        sa.UniqueConstraint("id", "payer_firm_id", name=op.f("uq_bulk_payments_id_payer_firm_id")),
        sa.UniqueConstraint(
            "payer_firm_id",
            "idempotency_key",
            name=op.f("uq_bulk_payments_payer_firm_id_idempotency_key"),
        ),
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("bulk_payment_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
        sa.Column("payee_firm_id", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_payments_amount_positive")),
        sa.CheckConstraint(
            "payer_firm_id <> payee_firm_id", name=op.f("ck_payments_payer_is_not_payee")
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_payments_position_not_negative")),
        sa.ForeignKeyConstraint(
            ["bulk_payment_id", "payer_firm_id"],
            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
            name=op.f("fk_payments_bulk_payment_id_payer_firm_id_bulk_payments"),
        ),
        sa.ForeignKeyConstraint(
            ["payee_firm_id"], ["firms.id"], name=op.f("fk_payments_payee_firm_id_firms")
        ),
        sa.ForeignKeyConstraint(
            ["payer_firm_id"], ["firms.id"], name=op.f("fk_payments_payer_firm_id_firms")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint(
            "bulk_payment_id", "position", name=op.f("uq_payments_bulk_payment_id_position")
        ),
    )


def downgrade() -> None:
    op.drop_table("payments")
    op.drop_table("bulk_payments")
    op.drop_table("api_keys")
    op.drop_table("firms")
