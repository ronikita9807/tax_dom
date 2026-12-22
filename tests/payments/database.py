from sqlalchemy import Engine, text


def read_balances(engine: Engine) -> dict[str, int]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT uuid, balance_cents FROM firms"))
        return {row.uuid: row.balance_cents for row in rows}


def count_rows(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        count: int = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        return count
