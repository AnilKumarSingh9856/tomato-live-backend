"""Shared application errors with stable codes and public messages."""

from typing import ClassVar


class ApplicationError(Exception):
    """Base class for failures that application callers can handle."""

    code: ClassVar[str] = "APPLICATION_ERROR"
    message: ClassVar[str] = "An application error occurred."

    def __init__(self) -> None:
        super().__init__()

    def __str__(self) -> str:
        return self.message


class AuthenticationError(ApplicationError):
    """Credentials are missing or invalid."""

    code = "AUTHENTICATION_ERROR"
    message = "Authentication is required or invalid."


class PermissionDeniedError(ApplicationError):
    """The caller lacks permission for the requested action."""

    code = "PERMISSION_DENIED"
    message = "You do not have permission to perform this action."


class ResourceNotFoundError(ApplicationError):
    """The requested resource could not be located."""

    code = "RESOURCE_NOT_FOUND"
    message = "The requested resource was not found."


class ConflictError(ApplicationError):
    """The current resource state prevents the operation."""

    code = "CONFLICT"
    message = "The operation conflicts with the current resource state."


class InvalidOperationError(ApplicationError):
    """The requested action violates an application rule."""

    code = "INVALID_OPERATION"
    message = "The requested operation is invalid."


class ServiceUnavailableError(ApplicationError):
    """A required service is temporarily unavailable."""

    code = "SERVICE_UNAVAILABLE"
    message = "The requested service is temporarily unavailable."
