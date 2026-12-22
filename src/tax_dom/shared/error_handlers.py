import logging
from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException

from tax_dom.shared.exceptions import (
    AppError,
    AuthenticationError,
    PermissionDeniedError,
    RequestDeniedError,
)

logger = logging.getLogger(__name__)

# PostgreSQL rolled the transaction back, so repeating the request is safe.
_ROLLED_BACK_BY_DATABASE = (
    pg_errors.LockNotAvailable,
    pg_errors.QueryCanceled,
    pg_errors.DeadlockDetected,
    pg_errors.IdleInTransactionSessionTimeout,
)


class ErrorDTO(BaseModel):
    """The only error body the API returns, whatever the status code."""

    model_config = ConfigDict(frozen=True)

    error_code: str
    message: str
    details: dict[str, object]


def register_error_handlers(app: FastAPI) -> None:
    app.exception_handler(RequestDeniedError)(_handle_request_denied)
    app.exception_handler(AuthenticationError)(_handle_unauthenticated)
    app.exception_handler(PermissionDeniedError)(_handle_permission_denied)
    app.exception_handler(RequestValidationError)(_handle_invalid_request)
    app.exception_handler(HTTPException)(_handle_http_exception)
    app.exception_handler(PoolTimeoutError)(_handle_database_failure)
    app.exception_handler(DBAPIError)(_handle_database_failure)
    app.exception_handler(Exception)(_handle_unexpected_error)


def _error_response(
    status: int,
    *,
    error_code: str,
    message: str,
    details: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorDTO(error_code=error_code, message=message, details=dict(details or {}))
    return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)


def _app_error_response(
    status: int, exc: AppError, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return _error_response(
        status,
        error_code=exc.error_code,
        message=exc.message,
        details=exc.details,
        headers=headers,
    )


def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
    return _app_error_response(HTTPStatus.UNPROCESSABLE_ENTITY, exc)


def _handle_unauthenticated(_: Request, exc: AuthenticationError) -> JSONResponse:
    # HTTP requires a challenge with every 401.
    return _app_error_response(HTTPStatus.UNAUTHORIZED, exc, {"WWW-Authenticate": "APIKey"})


def _handle_permission_denied(_: Request, exc: PermissionDeniedError) -> JSONResponse:
    return _app_error_response(HTTPStatus.FORBIDDEN, exc)


def _handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Only these fields: "input" would echo client data back and "ctx" may not be serializable.
    errors = [
        {"location": list(error["loc"]), "type": error["type"], "message": error["msg"]}
        for error in exc.errors()
    ]
    return _malformed_request_response({"errors": errors})


def _malformed_request_response(details: Mapping[str, object] | None = None) -> JSONResponse:
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code="invalid_request",
        message="The request is malformed.",
        details=details,
    )


def _handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
    """Cover errors raised by the framework itself, such as 404 and 405."""
    if exc.status_code == HTTPStatus.BAD_REQUEST:
        # FastAPI answers 400 to some unparsable bodies (such as invalid UTF-8) and 422 to
        # others; our contract has a single status for a malformed request.
        return _malformed_request_response()
    is_standard = exc.status_code in HTTPStatus
    return _error_response(
        exc.status_code,
        error_code=HTTPStatus(exc.status_code).name.lower() if is_standard else "http_error",
        message=str(exc.detail),
        headers=exc.headers,
    )


def _handle_database_failure(_: Request, exc: DBAPIError | PoolTimeoutError) -> JSONResponse:
    # The driver error only: the SQLAlchemy one repeats the whole statement.
    cause = exc if isinstance(exc, PoolTimeoutError) else exc.orig
    is_rolled_back = isinstance(cause, (PoolTimeoutError, *_ROLLED_BACK_BY_DATABASE))
    if not is_rolled_back and not isinstance(exc, OperationalError):
        raise exc  # A bug in our code, such as a broken constraint: answered with 500.
    logger.warning("database failure: %s: %s", type(cause).__name__, cause)
    if is_rolled_back:
        return _error_response(
            HTTPStatus.SERVICE_UNAVAILABLE,
            error_code="database_busy",
            message="The service is busy. Nothing was applied, the request can be repeated.",
        )
    # The connection may have been lost during COMMIT, so we must not claim either outcome.
    return _error_response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        error_code="database_unavailable",
        message="The database is unavailable. It is unknown whether the request was applied: "
        "repeating it is safe only with the same Idempotency-Key.",
    )


def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
    # Starlette re-raises the exception after responding, so the server logs the traceback.
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        error_code="internal_error",
        message="Unexpected server error.",
    )
