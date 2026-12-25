import json

from app.modules.users.enums import AccountStatus, UserRole


class TestUserRole:
    def test_supported_roles(self):
        assert {role.value for role in UserRole} == {
            "customer",
            "restaurant",
            "rider",
            "admin",
        }

    def test_json_serialization(self):
        assert json.dumps(UserRole.CUSTOMER) == '"customer"'


class TestAccountStatus:
    def test_supported_statuses(self):
        assert {status.value for status in AccountStatus} == {
            "active",
            "inactive",
            "suspended",
        }

    def test_json_serialization(self):
        assert json.dumps(AccountStatus.ACTIVE) == '"active"'
