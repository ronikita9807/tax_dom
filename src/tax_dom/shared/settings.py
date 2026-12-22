from functools import lru_cache
from typing import Annotated

from pydantic import Field, PositiveInt, UrlConstraints
from pydantic.networks import PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict

# SQLAlchemy maps a bare "postgresql://" to psycopg2, which is not installed.
type PsycopgDsn = Annotated[PostgresDsn, UrlConstraints(allowed_schemes=["postgresql+psycopg"])]


class Settings(BaseSettings):
    """Process configuration, read from environment variables and validated at startup."""

    # The database URL carries a password: keep it out of validation errors.
    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)

    database_url: PsycopgDsn = Field(repr=False)

    # Per worker process: instances * workers * (pool_size + max_overflow) must stay
    # below max_connections of the database.
    db_pool_size: PositiveInt = 10
    db_max_overflow: Annotated[int, Field(ge=0)] = 0
    db_pool_timeout_seconds: PositiveInt = 5
    db_connect_timeout_seconds: PositiveInt = 5

    # Zero would disable a timeout in PostgreSQL, hence the positive types.
    db_lock_timeout_ms: PositiveInt = 2_000
    db_statement_timeout_ms: PositiveInt = 5_000
    db_idle_in_transaction_timeout_ms: PositiveInt = 10_000


@lru_cache
def get_settings() -> Settings:
    return Settings.model_validate({})
