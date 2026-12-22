import pytest
from fastapi import FastAPI, HTTPException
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

    @app.post("/custom-status")
    def custom_status() -> None:  # pyright: ignore[reportUnusedFunction] - route
        raise HTTPException(status_code=499, detail="Client closed request.")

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


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"{", id="truncated"),
        pytest.param(b'{"amount": "\xff"}', id="invalid-utf8"),
        pytest.param(b"[" * 200_000, id="too-deep"),
        pytest.param(b'{"amount": ' + b"1" * 5_000 + b"}", id="huge-integer"),
    ],
)
def test_unparsable_body_returns_422(client: TestClient, content: bytes) -> None:
    response = client.post("/echo", content=content, headers={"Content-Type": "application/json"})

    assert response.status_code == 422
    assert response.json()["error_code"] == "invalid_request"


def test_wrong_method_keeps_status_and_allow_header(client: TestClient) -> None:
    response = client.get("/echo")

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json()["error_code"] == "method_not_allowed"


def test_non_standard_http_status_is_preserved(client: TestClient) -> None:
    response = client.post("/custom-status")

    assert response.status_code == 499
    assert response.json()["error_code"] == "http_error"


def test_unexpected_error_returns_500_without_internals(client: TestClient) -> None:
    response = client.post("/crash")

    assert response.status_code == 500
    assert response.json()["error_code"] == "internal_error"
    assert "internal secret" not in response.text
