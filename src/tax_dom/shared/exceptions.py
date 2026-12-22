from collections.abc import Mapping


class AppError(Exception):
    """Base class for expected failures that are reported to the client."""

    def __init__(
        self, *, error_code: str, message: str, details: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.details = dict(details or {})


class RequestDeniedError(AppError):
    """The request is well-formed but cannot be fulfilled; nothing was applied."""


class AuthenticationError(AppError):
    """The caller did not prove who it is."""


class PermissionDeniedError(AppError):
    """The caller is known but may not do this."""
