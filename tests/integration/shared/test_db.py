import time

import pytest
from anyio.to_thread import current_default_thread_limiter
from fastapi.testclient import TestClient
from sqlalchemy import text

from tax_dom.main import create_app
from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.settings import Settings


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        ("lock_timeout", "2s"),
        ("statement_timeout", "5s"),
        ("idle_in_transaction_session_timeout", "10s"),
    ],
)
def test_request_session_applies_database_timeouts(
    settings: Settings, option: str, expected: str
) -> None:
    app = create_app(settings)

    @app.get("/probe")
    def probe(session: SessionDep) -> str:  # pyright: ignore[reportUnusedFunction] - route
        value: str = session.execute(
            text("SELECT current_setting(:option)"), {"option": option}
        ).scalar_one()
        return value

    with TestClient(app) as client:
        response = client.get("/probe")

    assert response.json() == expected


def test_handler_threads_do_not_exceed_connection_pool(database_url: str) -> None:
    app = create_app(
        Settings.model_validate(
            {"database_url": database_url, "db_pool_size": 3, "db_max_overflow": 1}
        )
    )

    @app.get("/probe")
    async def probe() -> float:  # pyright: ignore[reportUnusedFunction] - route
        return current_default_thread_limiter().total_tokens

    with TestClient(app) as client:
        response = client.get("/probe")

    assert response.json() == 4


def test_idle_transaction_timeout_returns_503(database_url: str) -> None:
    app = create_app(
        Settings.model_validate(
            {"database_url": database_url, "db_idle_in_transaction_timeout_ms": 50}
        )
    )

    @app.get("/probe")
    def probe(session: SessionDep) -> None:  # pyright: ignore[reportUnusedFunction] - route
        session.execute(text("SELECT 1"))
        time.sleep(0.3)
        session.execute(text("SELECT 1"))

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/probe")

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_busy"


def test_bug_in_a_query_stays_500(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/probe")
    def probe(session: SessionDep) -> None:  # pyright: ignore[reportUnusedFunction] - route
        session.execute(text("SELECT 1 / 0"))

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/probe")

    assert response.status_code == 500
    assert response.json()["error_code"] == "internal_error"
