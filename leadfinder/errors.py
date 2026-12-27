"""Application error types mapped to consistent HTTP responses."""
from __future__ import annotations


class AppError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None, details=None):
        super().__init__(message)
        self.message = message
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code
        self.details = details

    def to_dict(self) -> dict:
        body = {"error": {"code": self.code, "message": self.message}}
        if self.details:
            body["error"]["details"] = self.details
        return body


class ValidationError(AppError):
    status = 422
    code = "validation_error"


class NotFound(AppError):
    status = 404
    code = "not_found"


class Conflict(AppError):
    status = 409
    code = "conflict"


class ProviderError(AppError):
    """Failure talking to an external discovery provider."""
    status = 502
    code = "provider_error"

    def __init__(self, message: str, *, retryable: bool = False, **kw):
        super().__init__(message, **kw)
        self.retryable = retryable


class ProviderNotConfigured(AppError):
    status = 400
    code = "provider_not_configured"
