"""Everything that integration tests do with the real database and the running application."""

import time
from collections.abc import Mapping
from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text

from tax_dom.auth.api_keys import hash_api_key
from tests.sample import BALANCES


def api_key_of(firm_uuid: str) -> str:
    return f"test-key-of-{firm_uuid}"


def seed_firms(engine: Engine, balances_cents: Mapping[str, int] = BALANCES) -> None:
    """Fill the tables with firms and one API key for each; ids follow the order of the mapping."""
    with engine.begin() as connection:
        for uuid, balance_cents in balances_cents.items():
            firm_id = connection.execute(
                text(
                    "INSERT INTO firms (name, balance_cents, uuid) "
                    "VALUES (:name, :balance_cents, :uuid) RETURNING id"
                ),
                {"name": f"Firm {uuid}", "balance_cents": balance_cents, "uuid": uuid},
            ).scalar_one()
            connection.execute(
                text("INSERT INTO api_keys (firm_id, key_hash) VALUES (:firm_id, :key_hash)"),
                {"firm_id": firm_id, "key_hash": hash_api_key(api_key_of(uuid))},
            )


def pay(client: TestClient, request: dict[str, Any], key: str | None = None) -> Response:
    """Send the request with the API key of its payer."""
    headers = {"X-API-Key": api_key_of(request["payer_firm_uuid"])}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/bulk-payments", json=request, headers=headers)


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
