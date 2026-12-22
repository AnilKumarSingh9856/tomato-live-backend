"""User account lifecycle definitions, independent of soft deletion."""

from enum import StrEnum


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    SUSPENDED = "SUSPENDED"
