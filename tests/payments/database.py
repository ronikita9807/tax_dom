import time

from sqlalchemy import Engine, text


def read_balances(engine: Engine) -> dict[str, int]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT uuid, balance_cents FROM firms"))
        return {row.uuid: row.balance_cents for row in rows}


def count_rows(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        count: int = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        return count


def wait_for_blocked_queries(engine: Engine, count: int) -> None:
    """Return once ``count`` queries wait for a lock, so that tests do not rely on sleeping."""
    deadline = time.monotonic() + 5
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while time.monotonic() < deadline:
            blocked: int = connection.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            ).scalar_one()
            if blocked >= count:
                return
            time.sleep(0.01)
    raise AssertionError(f"expected {count} blocked queries")
