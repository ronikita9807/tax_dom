from fastapi.testclient import TestClient

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings


def test_health_with_database_returns_200_without_api_key(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_without_database_returns_503() -> None:
    settings = Settings.model_validate(
        {"database_url": "postgresql+psycopg://user:pw@127.0.0.1:1/app"}
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 503
