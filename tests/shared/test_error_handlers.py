import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from tax_dom.shared.error_handlers import register_error_handlers
from tax_dom.shared.exceptions import RequestDeniedError


class Body(BaseModel):
    amount: int


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    register_error_handlers(app)

    @app.post("/echo")
    def echo(body: Body) -> int:  # pyright: ignore[reportUnusedFunction] - route
        return body.amount

    @app.post("/denied")
    def denied() -> None:  # pyright: ignore[reportUnusedFunction] - route
        raise RequestDeniedError(
            error_code="insufficient_funds", message="Not enough funds.", details={"missing": 1}
        )

    @app.post("/crash")
    def crash() -> None:  # pyright: ignore[reportUnusedFunction] - route
        raise RuntimeError("internal secret")

    return TestClient(app, raise_server_exceptions=False)


def test_denied_request_returns_422_with_error_code(client: TestClient) -> None:
    response = client.post("/denied")

    assert response.status_code == 422
    assert response.json() == {
        "error_code": "insufficient_funds",
        "message": "Not enough funds.",
        "details": {"missing": 1},
    }


def test_invalid_body_returns_422_without_echoing_input(client: TestClient) -> None:
    response = client.post("/echo", json={"amount": "not-a-number"})

    assert response.status_code == 422
    assert response.json()["error_code"] == "invalid_request"
    assert response.json()["details"]["errors"][0]["location"] == ["body", "amount"]
    assert "not-a-number" not in response.text


def test_malformed_json_returns_422(client: TestClient) -> None:
    response = client.post("/echo", content="{", headers={"Content-Type": "application/json"})

    assert response.status_code == 422
    assert response.json()["error_code"] == "invalid_request"


def test_wrong_method_keeps_status_and_allow_header(client: TestClient) -> None:
    response = client.get("/echo")

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json()["error_code"] == "method_not_allowed"


def test_unexpected_error_returns_500_without_internals(client: TestClient) -> None:
    response = client.post("/crash")

    assert response.status_code == 500
    assert response.json()["error_code"] == "internal_error"
    assert "internal secret" not in response.text
