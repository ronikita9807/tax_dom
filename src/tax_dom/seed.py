"""Fill the database with the firms of the brief: ``python -m tax_dom.seed``.

For local runs only: the API keys below are public.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tax_dom.auth.api_keys import hash_api_key
from tax_dom.auth.orm import ApiKeyRow
from tax_dom.payments.infra.orm import FirmRow
from tax_dom.shared.db import build_engine
from tax_dom.shared.settings import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DemoFirm:
    id: int
    name: str
    balance_cents: int
    uuid: str
    api_key: str


DEMO_FIRMS = (
    DemoFirm(
        id=1,
        name="Pinecrest CPA Group",
        balance_cents=5_000_000,
        uuid="3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
        api_key="demo-key-pinecrest",
    ),
    DemoFirm(
        id=2,
        name="Lopez Bookkeeping",
        balance_cents=50_000,
        uuid="8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
        api_key="demo-key-lopez",
    ),
    DemoFirm(
        id=3,
        name="Nair Tax Services",
        balance_cents=200_000,
        uuid="e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25",
        api_key="demo-key-nair",
    ),
)


def seed(session: Session) -> None:
    """Add the demo firms that are missing; existing ones keep their balances.

    Fails and changes nothing if another firm already has one of the ids: this is not a demo
    database, and a public key must never open the balance of a real firm.
    """
    with session.begin():
        session.execute(
            insert(FirmRow)
            .values(
                [
                    {
                        "id": firm.id,
                        "name": firm.name,
                        "balance_cents": firm.balance_cents,
                        "uuid": firm.uuid,
                    }
                    for firm in DEMO_FIRMS
                ]
            )
            # Only the same firm may be skipped, any other conflict is an error.
            .on_conflict_do_nothing(index_elements=[FirmRow.uuid])
        )
        # Not the ids above: a firm that already existed may have a different one.
        rows = session.execute(
            select(FirmRow.uuid, FirmRow.id).where(FirmRow.uuid.in_([f.uuid for f in DEMO_FIRMS]))
        )
        firm_ids = {row.uuid: row.id for row in rows}
        session.execute(
            insert(ApiKeyRow)
            .values(
                [
                    {"firm_id": firm_ids[firm.uuid], "key_hash": hash_api_key(firm.api_key)}
                    for firm in DEMO_FIRMS
                ]
            )
            .on_conflict_do_nothing(index_elements=[ApiKeyRow.key_hash])
        )
        # Explicit ids do not advance the sequence: without this the next firm would get id 1.
        session.execute(
            select(
                func.setval(
                    func.pg_get_serial_sequence("firms", "id"),
                    select(func.max(FirmRow.id)).scalar_subquery(),
                )
            )
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    engine = build_engine(get_settings())
    try:
        with Session(engine) as session:
            seed(session)
    finally:
        engine.dispose()
    logger.info("demo firms are ready")


if __name__ == "__main__":
    main()
