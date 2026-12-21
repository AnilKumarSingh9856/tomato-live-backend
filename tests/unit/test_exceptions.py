"""Contracts for shared errors and their module-specific subclasses."""

import logging
import pickle
import re

import pytest

from app.core.exceptions import (
    ApplicationError,
    AuthenticationError,
    ConflictError,
    InvalidOperationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ServiceUnavailableError,
)

CONTRACTS = {
    ApplicationError: ("APPLICATION_ERROR", "An application error occurred."),
    AuthenticationError: (
        "AUTHENTICATION_ERROR",
        "Authentication is required or invalid.",
    ),
    PermissionDeniedError: (
        "PERMISSION_DENIED",
        "You do not have permission to perform this action.",
    ),
    ResourceNotFoundError: (
        "RESOURCE_NOT_FOUND",
        "The requested resource was not found.",
    ),
    ConflictError: (
        "CONFLICT",
        "The operation conflicts with the current resource state.",
    ),
    InvalidOperationError: ("INVALID_OPERATION", "The requested operation is invalid."),
    ServiceUnavailableError: (
        "SERVICE_UNAVAILABLE",
        "The requested service is temporarily unavailable.",
    ),
}


@pytest.mark.parametrize("error_type", CONTRACTS)
def test_public_contract(error_type):
    error = error_type()
    assert (error.code, error.message) == CONTRACTS[error_type]
    assert type(error.code) is str
    assert re.fullmatch(r"[A-Z]+(?:_[A-Z]+)*", error.code)
    assert type(error.message) is str
    assert error.message.strip()
    assert str(error) == error.message
    assert not hasattr(error, "status_code")


def test_unique_codes():
    assert len({error_type.code for error_type in CONTRACTS}) == len(CONTRACTS)


@pytest.mark.parametrize("error_type", CONTRACTS)
def test_hierarchy(error_type):
    assert issubclass(ApplicationError, Exception)
    with pytest.raises(ApplicationError) as caught:
        raise error_type()
    assert type(caught.value) is error_type
    for category in CONTRACTS:
        if category not in (ApplicationError, error_type):
            assert not isinstance(caught.value, category)


@pytest.mark.parametrize("error_type", CONTRACTS)
def test_zero_argument_reconstruction(error_type, caplog):
    caplog.set_level(logging.DEBUG)
    error = error_type()
    assert error.args == ()
    assert str(error_type(*error.args)) == error.message
    assert not caplog.records


@pytest.mark.parametrize("error_type", CONTRACTS)
def test_rejects_runtime_inputs(error_type):
    with pytest.raises(TypeError):
        error_type("custom message")
    with pytest.raises(TypeError):
        error_type(message="custom message")
    with pytest.raises(TypeError):
        error_type(details={"key": "value"})


@pytest.mark.parametrize("error_type", CONTRACTS)
def test_pickle_round_trip(error_type):
    error = error_type()
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is error_type
    assert restored.args == ()
    assert restored.code == error.code
    assert restored.message == str(restored) == error.message


def test_specialized_conflict():
    class OfferExpiredError(ConflictError):
        code = "OFFER_EXPIRED"
        message = "The rider offer has expired."

    with pytest.raises(ConflictError) as caught:
        raise OfferExpiredError()
    assert isinstance(caught.value, ApplicationError)
    assert caught.value.code == "OFFER_EXPIRED"
    assert str(caught.value) == "The rider offer has expired."
    for parent in (ConflictError, ApplicationError):
        assert (parent.code, parent.message) == CONTRACTS[parent]


def test_chaining_preserves_cause_and_public_message():
    cause = ConnectionError("synthetic-secret")
    with pytest.raises(ServiceUnavailableError) as caught:
        raise ServiceUnavailableError() from cause
    assert caught.value.__cause__ is cause
    assert str(caught.value) == ServiceUnavailableError.message
    assert "synthetic-secret" not in str(caught.value)
