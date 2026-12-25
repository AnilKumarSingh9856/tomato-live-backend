"""User roles and account lifecycle states."""

from enum import StrEnum


class UserRole(StrEnum):
    """Supported application roles."""

    CUSTOMER = "customer"
    RESTAURANT = "restaurant"
    RIDER = "rider"
    ADMIN = "admin"


class AccountStatus(StrEnum):
    """Supported account lifecycle states."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
