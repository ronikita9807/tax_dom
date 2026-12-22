from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from tax_dom.auth.orm import ApiKeyRow
from tax_dom.payments.infra.orm import FirmRow


def hash_api_key(key: str) -> str:
    """A fast hash is enough: keys are long and random, so they cannot be guessed offline."""
    return sha256(key.encode()).hexdigest()


def find_firm_by_api_key(session: Session, key: str) -> UUID | None:
    firm_uuid = session.execute(
        select(FirmRow.uuid)
        .join(ApiKeyRow, ApiKeyRow.firm_id == FirmRow.id)
        .where(ApiKeyRow.key_hash == hash_api_key(key))
    ).scalar_one_or_none()
    return None if firm_uuid is None else UUID(firm_uuid)
