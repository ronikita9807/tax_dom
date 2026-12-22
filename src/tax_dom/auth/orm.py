from sqlalchemy import CheckConstraint, ForeignKey, Identity, Text
from sqlalchemy.orm import Mapped, mapped_column

from tax_dom.shared.db import Base


class ApiKeyRow(Base):
    """An API key of a firm; a firm may have several, which allows rotation."""

    __tablename__ = "api_keys"
    __table_args__ = (
        # Rejects a plain key stored by mistake.
        CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name="key_hash_is_sha256"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    key_hash: Mapped[str] = mapped_column(Text, unique=True)
