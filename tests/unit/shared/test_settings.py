import pytest
from pydantic import ValidationError

from tax_dom.shared.settings import Settings


def test_settings_without_database_url_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValidationError, match="database_url"):
        Settings.model_validate({})


def test_settings_are_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pw@db/app")
    monkeypatch.setenv("DB_LOCK_TIMEOUT_MS", "150")

    settings = Settings.model_validate({})

    assert str(settings.database_url) == "postgresql+psycopg://user:pw@db/app"
    assert settings.db_lock_timeout_ms == 150


def test_settings_with_wrong_driver_fail_without_leaking_password() -> None:
    with pytest.raises(ValidationError) as error:
        Settings.model_validate({"database_url": "postgresql://user:s3cret@db/app"})

    assert "s3cret" not in str(error.value)


def test_settings_repr_does_not_leak_password() -> None:
    settings = Settings.model_validate(
        {"database_url": "postgresql+psycopg://user:s3cret@db/app"},
    )

    assert "s3cret" not in repr(settings)
