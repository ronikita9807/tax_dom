from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from tax_dom.auth.api_keys import find_firm_by_api_key
from tax_dom.seed import DEMO_FIRMS, seed
from tests.integration.helpers import count_rows, read_balances
from tests.sample import BALANCES, LOPEZ


def test_seed_creates_firms_of_the_brief_with_api_keys(engine: Engine) -> None:
    with Session(engine) as session:
        seed(session)
        owners = [find_firm_by_api_key(session, firm.api_key) for firm in DEMO_FIRMS]

    assert read_balances(engine) == BALANCES
    assert owners == [UUID(firm.uuid) for firm in DEMO_FIRMS]


def test_repeated_seed_keeps_changed_balances(engine: Engine) -> None:
    with Session(engine) as session:
        seed(session)
        with session.begin():
            session.execute(
                text("UPDATE firms SET balance_cents = 1 WHERE uuid = :uuid"), {"uuid": LOPEZ}
            )
        seed(session)

    assert read_balances(engine) == BALANCES | {LOPEZ: 1}
    assert count_rows(engine, "api_keys") == 3


def test_firm_added_after_seed_gets_a_free_id(engine: Engine) -> None:
    with Session(engine) as session:
        seed(session)

    with engine.begin() as connection:
        firm_id = connection.execute(
            text(
                "INSERT INTO firms (name, balance_cents, uuid) "
                "VALUES ('New', 0, '00000000-0000-4000-8000-000000000000') RETURNING id"
            )
        ).scalar_one()

    assert firm_id == 4
