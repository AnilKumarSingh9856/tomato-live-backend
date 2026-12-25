"""Account lifecycle vocabulary belongs to the users module."""

from enum import StrEnum

import pytest

from app.modules.users.enums import AccountStatus


def test_account_status_contract():
    assert issubclass(AccountStatus, StrEnum)
    assert {
        name: member.value for name, member in AccountStatus.__members__.items()
    } == {
        "ACTIVE": "ACTIVE",
        "INACTIVE": "INACTIVE",
        "SUSPENDED": "SUSPENDED",
    }
    assert len(AccountStatus.__members__) == len(AccountStatus) == 3
    assert "DELETED" not in AccountStatus.__members__


@pytest.mark.parametrize("value", ["ACTIVE", "INACTIVE", "SUSPENDED"])
def test_string_conversion(value):
    member = AccountStatus(value)
    assert member.value == str(member) == value
    assert member == value


@pytest.mark.parametrize(
    "value", ["DELETED", "active", "PENDING", "LOCKED", "", "unknown"]
)
def test_invalid_status(value):
    with pytest.raises(ValueError):
        AccountStatus(value)
