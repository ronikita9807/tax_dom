"""The sample of the brief."""

from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response

PINECREST = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
LOPEZ = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
NAIR = "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"
UNKNOWN = "00000000-0000-4000-8000-000000000000"

BALANCES = {PINECREST: 5_000_000, LOPEZ: 50_000, NAIR: 200_000}
API_KEYS = {uuid: f"test-key-of-{uuid}" for uuid in BALANCES}


# Any: raw JSON bodies.
def payment(payee: str, amount: str, description: str = "") -> dict[str, Any]:
    return {"amount": amount, "payee_firm_uuid": payee, "description": description}


def bulk_payment(payer: str, *payments: dict[str, Any]) -> dict[str, Any]:
    return {"payer_firm_uuid": payer, "payments": list(payments)}


SAMPLE_REQUEST = bulk_payment(
    PINECREST,
    payment(NAIR, "6250", "Overflow returns, August 2026"),
    payment(NAIR, "5800.5", "Amended returns, August 2026"),
    payment(LOPEZ, "1200.75", "Bookkeeping cleanup, 3 clients"),
)


def pay(client: TestClient, request: dict[str, Any], key: str | None = None) -> Response:
    """Send the request with the API key of its payer."""
    headers = {"X-API-Key": API_KEYS[request["payer_firm_uuid"]]}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/bulk-payments", json=request, headers=headers)
