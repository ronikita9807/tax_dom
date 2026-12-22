from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

from tax_dom.shared.exceptions import RequestDeniedError


class ErrorDTO(BaseModel):
    """The only error body the API returns, whatever the status code."""

    model_config = ConfigDict(frozen=True)

    error_code: str
    message: str
    details: dict[str, object]


def register_error_handlers(app: FastAPI) -> None:
    app.exception_handler(RequestDeniedError)(_handle_request_denied)
    app.exception_handler(RequestValidationError)(_handle_invalid_request)
    app.exception_handler(HTTPException)(_handle_http_exception)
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


def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code=exc.error_code,
        message=exc.message,
        details=exc.details,
    )


def _handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Only these fields: "input" would echo client data back and "ctx" may not be serializable.
    errors = [
        {"location": list(error["loc"]), "type": error["type"], "message": error["msg"]}
        for error in exc.errors()
    ]
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code="invalid_request",
        message="The request is malformed.",
        details={"errors": errors},
    )


def _handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
    """Cover errors raised by the framework itself, such as 404 and 405."""
    status = HTTPStatus(exc.status_code)
    return _error_response(
        status, error_code=status.name.lower(), message=str(exc.detail), headers=exc.headers
    )


def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
    # Starlette re-raises the exception after responding, so the server logs the traceback.
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        error_code="internal_error",
        message="Unexpected server error.",
    )
