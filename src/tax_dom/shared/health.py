from http import HTTPStatus

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.error_handlers import ErrorDTO

router = APIRouter(tags=["health"])


class HealthDTO(BaseModel):
    model_config = ConfigDict(frozen=True, json_schema_extra={"example": {"status": "ok"}})

    status: str


@router.get(
    "/health",
    summary="Check that the instance can serve requests",
    responses={
        HTTPStatus.SERVICE_UNAVAILABLE: {
            "model": ErrorDTO,
            "description": "The database is busy or unavailable.",
        }
    },
)
def get_health(session: SessionDep) -> HealthDTO:
    """Run a trivial query, so that a load balancer skips an instance without a database.

    Needs no API key. Answers **503** if the database does not respond.
    """
    with session.begin():
        session.execute(text("SELECT 1"))
    return HealthDTO(status="ok")
