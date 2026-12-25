from sqlalchemy import UniqueConstraint, Uuid
from sqlalchemy.orm import configure_mappers

from app.modules.users.enums import AccountStatus, UserRole
from app.modules.users.models import User


class TestUserModel:
    def test_mapper_configuration(self):
        configure_mappers()

    def test_table_name(self):
        assert User.__tablename__ == "users"

    def test_primary_key(self):
        column = User.__table__.c.id

        assert column.primary_key
        assert isinstance(column.type, Uuid)

    def test_required_columns(self):
        columns = User.__table__.c

        for name in (
            "full_name",
            "email",
            "password_hash",
            "role",
            "status",
            "created_at",
            "updated_at",
        ):
            assert not columns[name].nullable

    def test_email_unique_constraint(self):
        constraints = User.__table__.constraints

        assert any(
            isinstance(constraint, UniqueConstraint)
            and list(constraint.columns.keys()) == ["email"]
            for constraint in constraints
        )

    def test_role_has_no_default(self):
        column = User.__table__.c.role

        assert column.default is None
        assert column.server_default is None

    def test_default_account_status(self):
        column = User.__table__.c.status

        assert column.default.arg == AccountStatus.ACTIVE

    def test_enum_values(self):
        columns = User.__table__.c

        assert columns.role.type.enums == [role.value for role in UserRole]
        assert columns.status.type.enums == [status.value for status in AccountStatus]

    def test_audit_foreign_keys(self):
        columns = User.__table__.c

        for name in ("created_by", "updated_by", "deleted_by"):
            column = columns[name]

            assert column.nullable
            assert len(column.foreign_keys) == 1

            foreign_key = next(iter(column.foreign_keys))

            assert foreign_key.target_fullname == "users.id"
            assert foreign_key.ondelete == "RESTRICT"

    def test_soft_delete_fields(self):
        columns = User.__table__.c

        assert columns.deleted_at.nullable
        assert columns.deleted_by.nullable
