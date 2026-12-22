from typing import Annotated
from uuid import UUID

from fastapi import Depends, Security
from fastapi.security import APIKeyHeader

from tax_dom.auth.api_keys import find_firm_by_api_key
from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.exceptions import AuthenticationError

_api_key_header = APIKeyHeader(
    name="X-API-Key", description="API key of the paying firm.", auto_error=False
)


def get_caller_firm_uuid(
    session: SessionDep, api_key: Annotated[str | None, Security(_api_key_header)]
) -> UUID:
    """Return the firm that owns the API key of the request."""
    firm_uuid = None
    if api_key:
        # The transaction ends here: the handler runs in another thread, and a connection kept
        # in between could stall the pool.
        with session.begin():
            firm_uuid = find_firm_by_api_key(session, api_key)
    if firm_uuid is None:
        # One answer for both cases; the key itself is never logged or returned.
        raise AuthenticationError(
            error_code="invalid_api_key", message="The X-API-Key header is missing or unknown."
        )
    return firm_uuid


type CallerFirmUuidDep = Annotated[UUID, Depends(get_caller_firm_uuid)]
