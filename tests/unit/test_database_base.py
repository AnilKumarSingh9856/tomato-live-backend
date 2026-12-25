"""Validate composable mappings and PostgreSQL DDL without database connections."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    func,
    inspect,
    select,
    update,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.schema import CreateIndex, CreateTable

from app.infrastructure.database.base import (
    AuditMixin,
    Base,
    CreatedAtMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


@pytest.fixture
def models():
    original_tables = dict(Base.metadata.tables)

    class TestBase(DeclarativeBase):
        metadata = MetaData(naming_convention=dict(Base.metadata.naming_convention))

    class User(
        UUIDPrimaryKeyMixin, TimestampMixin, AuditMixin, SoftDeleteMixin, TestBase
    ):
        __tablename__ = "users"

    class Restaurant(
        UUIDPrimaryKeyMixin, TimestampMixin, AuditMixin, SoftDeleteMixin, TestBase
    ):
        __tablename__ = "restaurants"
        name: Mapped[str] = mapped_column(String(80), unique=True)
        area: Mapped[str] = mapped_column(String(80), index=True)
        __table_args__ = (CheckConstraint("name <> ''", name="name_not_empty"),)

    class Event(UUIDPrimaryKeyMixin, CreatedAtMixin, TestBase):
        __tablename__ = "events"

    class Custom(AuditMixin, TestBase):
        __tablename__ = "custom"
        sequence: Mapped[int] = mapped_column(Integer, primary_key=True)

    class DeletionOnly(SoftDeleteMixin, TestBase):
        __tablename__ = "deletions"
        sequence: Mapped[int] = mapped_column(Integer, primary_key=True)

    try:
        yield SimpleNamespace(
            base=TestBase,
            user=User,
            restaurant=Restaurant,
            event=Event,
            custom=Custom,
            deletion=DeletionOnly,
        )
    finally:
        TestBase.registry.dispose()
        assert dict(Base.metadata.tables) == original_tables


def ddl(model):
    return str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))


def test_base_has_shared_metadata_without_forced_columns():
    assert issubclass(Base, DeclarativeBase)
    assert isinstance(Base.metadata, MetaData)
    assert Base.registry.metadata is Base.metadata
    assert "__table__" not in Base.__dict__
    assert not any(
        hasattr(Base, name)
        for name in (
            "id",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
            "deleted_at",
            "deleted_by",
        )
    )


def test_uuid7_is_generated_per_insert(models):
    column = models.event.__table__.c.id
    assert isinstance(column.type, Uuid) and column.type.as_uuid
    assert column.type.python_type is UUID
    assert column.primary_key and not column.nullable
    assert column.default.is_callable and column.server_default is None
    identifiers = [column.default.arg(None) for _ in range(32)]
    assert all(isinstance(value, UUID) and value.version == 7 for value in identifiers)
    assert len(set(identifiers)) == len(identifiers)
    assert models.event().id is None  # SQLAlchemy's insert default, not construction.


@pytest.mark.parametrize("name", ["created_at", "updated_at"])
def test_timestamp_defaults(models, name):
    column = models.user.__table__.c[name]
    assert isinstance(column.type, DateTime) and column.type.timezone
    assert not column.nullable and column.default is None
    assert (
        str(column.server_default.arg.compile(dialect=postgresql.dialect()))
        == "statement_timestamp()"
    )
    assert (
        f"{name} TIMESTAMP WITH TIME ZONE DEFAULT statement_timestamp() NOT NULL"
        in ddl(models.user)
    )
    if name == "updated_at":
        assert (
            str(column.onupdate.arg.compile(dialect=postgresql.dialect()))
            == "statement_timestamp()"
        )
        assert column.server_onupdate is None
    else:
        assert column.onupdate is None


def test_sqlalchemy_update_uses_statement_timestamp(models):
    statement = update(models.restaurant).values(name="updated")
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "updated_at=statement_timestamp()" in sql
    assert "created_at=" not in sql
    explicit = update(models.restaurant).values(
        updated_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    assert "statement_timestamp()" not in str(
        explicit.compile(dialect=postgresql.dialect())
    )


@pytest.mark.parametrize("model_name", ["user", "restaurant", "custom"])
@pytest.mark.parametrize("name", ["created_by", "updated_by"])
def test_audit_columns(models, model_name, name):
    model = getattr(models, model_name)
    column = model.__table__.c[name]
    assert isinstance(column.type, Uuid) and column.type.as_uuid
    assert column.type.python_type is UUID
    assert column.nullable and not column.primary_key
    assert not column.index
    assert (
        column.default
        is column.server_default
        is column.onupdate
        is column.server_onupdate
        is None
    )
    (foreign_key,) = column.foreign_keys
    assert foreign_key.target_fullname == "users.id"
    assert foreign_key.column is models.user.__table__.c.id
    assert foreign_key.ondelete == "RESTRICT"
    assert foreign_key.constraint.name == f"fk_{model.__tablename__}_{name}_users"
    assert not inspect(model).relationships
    instance = model()
    assert getattr(instance, name) is None


def test_soft_delete_column_contract(models):
    table = models.user.__table__
    deleted_at = table.c.deleted_at
    assert isinstance(deleted_at.type, DateTime) and deleted_at.type.timezone
    assert deleted_at.nullable
    deleted_by = table.c.deleted_by
    assert isinstance(deleted_by.type, Uuid) and deleted_by.type.as_uuid
    assert deleted_by.nullable and not deleted_by.primary_key
    (foreign_key,) = deleted_by.foreign_keys
    assert foreign_key.target_fullname == "users.id"
    assert foreign_key.column is table.c.id
    assert foreign_key.ondelete == "RESTRICT"
    assert foreign_key.constraint.name == "fk_users_deleted_by_users"
    for column in (deleted_at, deleted_by):
        assert (
            column.default
            is column.server_default
            is column.onupdate
            is column.server_onupdate
            is None
        )
        assert not column.index
    assert "is_deleted" not in table.c
    assert not any(
        isinstance(constraint, CheckConstraint) for constraint in table.constraints
    )


def test_is_deleted_is_read_only_and_does_not_populate_actors(models):
    instance = models.user()
    assert instance.deleted_at is None and instance.deleted_by is None
    assert instance.is_deleted is False
    instance.deleted_at = datetime(2026, 1, 1, tzinfo=UTC)
    assert instance.is_deleted is True and instance.deleted_by is None
    with pytest.raises(AttributeError):
        instance.is_deleted = False
    instance.deleted_at = None
    assert instance.is_deleted is False


def test_independently_selectable_mixins(models):
    assert set(models.event.__table__.c.keys()) == {"id", "created_at"}
    assert set(models.custom.__table__.c.keys()) == {
        "sequence",
        "created_by",
        "updated_by",
    }
    assert set(models.deletion.__table__.c.keys()) == {
        "sequence",
        "deleted_at",
        "deleted_by",
    }
    assert not hasattr(models.event, "is_deleted")
    assert models.custom.__table__.primary_key.columns.keys() == ["sequence"]
    assert models.base.metadata is not Base.metadata
    assert all(
        table.metadata is models.base.metadata
        for table in models.base.metadata.tables.values()
    )


def test_concrete_models_have_independent_columns(models):
    for name in (
        "id",
        "created_at",
        "updated_at",
        "created_by",
        "updated_by",
        "deleted_at",
        "deleted_by",
    ):
        first = models.user.__table__.c[name]
        second = models.restaurant.__table__.c[name]
        assert first is not second
        assert first.table is models.user.__table__
        assert second.table is models.restaurant.__table__
        if first.foreign_keys:
            assert next(iter(first.foreign_keys)) is not next(iter(second.foreign_keys))


def test_soft_delete_visibility_is_explicit(models):
    all_rows = str(select(models.user).compile(dialect=postgresql.dialect()))
    active_rows = str(
        select(models.user)
        .where(models.user.deleted_at.is_(None))
        .compile(dialect=postgresql.dialect())
    )
    assert "WHERE" not in all_rows
    assert "WHERE users.deleted_at IS NULL" in active_rows


def test_postgresql_ddl_resolves_all_foreign_keys(models):
    for model in (
        models.user,
        models.restaurant,
        models.event,
        models.custom,
        models.deletion,
    ):
        sql = ddl(model)
        assert f"CREATE TABLE {model.__tablename__}" in sql
        for foreign_key in model.__table__.foreign_keys:
            assert foreign_key.column is models.user.__table__.c.id
            assert (
                f"FOREIGN KEY({foreign_key.parent.name}) REFERENCES users (id) ON DELETE RESTRICT"
                in sql
            )
        assert "is_deleted" not in sql
    assert ddl(models.user).count("REFERENCES users (id) ON DELETE RESTRICT") == 3
    assert ddl(models.restaurant).count("REFERENCES users (id) ON DELETE RESTRICT") == 3


def test_single_column_names_in_postgresql_ddl(models):
    sql = ddl(models.restaurant)
    assert "CONSTRAINT pk_restaurants PRIMARY KEY (id)" in sql
    assert "CONSTRAINT uq_restaurants_name UNIQUE (name)" in sql
    assert "CONSTRAINT ck_restaurants_name_not_empty CHECK (name <> '')" in sql
    for name in ("created_by", "updated_by", "deleted_by"):
        assert f"CONSTRAINT fk_restaurants_{name}_users FOREIGN KEY({name})" in sql
        assert f"CONSTRAINT fk_users_{name}_users FOREIGN KEY({name})" in ddl(
            models.user
        )
    (index,) = models.restaurant.__table__.indexes
    assert index.name == "ix_restaurants_area"
    assert str(CreateIndex(index).compile(dialect=postgresql.dialect())) == (
        "CREATE INDEX ix_restaurants_area ON restaurants (area)"
    )


def test_composite_names_distinguish_subsequent_columns():
    metadata = MetaData(naming_convention=dict(Base.metadata.naming_convention))
    Table(
        "parents",
        metadata,
        Column("tenant_id", Integer, primary_key=True),
        Column("id", Integer, primary_key=True),
    )
    table = Table(
        "links",
        metadata,
        Column("tenant_id", Integer, primary_key=True),
        Column("first_id", Integer, primary_key=True),
        Column("second_id", Integer),
        UniqueConstraint("tenant_id", "first_id"),
        UniqueConstraint("tenant_id", "second_id"),
        ForeignKeyConstraint(
            ["tenant_id", "first_id"], ["parents.tenant_id", "parents.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "second_id"], ["parents.tenant_id", "parents.id"]
        ),
    )
    first = Index(None, table.c.tenant_id, table.c.first_id)
    second = Index(None, table.c.tenant_id, table.c.second_id)
    assert table.primary_key.name == "pk_links"
    assert {c.name for c in table.constraints if isinstance(c, UniqueConstraint)} == {
        "uq_links_tenant_id_first_id",
        "uq_links_tenant_id_second_id",
    }
    assert {c.name for c in table.foreign_key_constraints} == {
        "fk_links_tenant_id_first_id_parents",
        "fk_links_tenant_id_second_id_parents",
    }
    assert {first.name, second.name} == {
        "ix_links_tenant_id_first_id",
        "ix_links_tenant_id_second_id",
    }
    sql = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert "CONSTRAINT pk_links PRIMARY KEY (tenant_id, first_id)" in sql
    for suffix in ("first_id", "second_id"):
        assert (
            f"CONSTRAINT uq_links_tenant_id_{suffix} UNIQUE (tenant_id, {suffix})"
            in sql
        )
        assert (
            f"CONSTRAINT fk_links_tenant_id_{suffix}_parents FOREIGN KEY(tenant_id, {suffix}) REFERENCES parents (tenant_id, id)"
            in sql
        )
    for index in (first, second):
        compiled = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
        assert f"CREATE INDEX {index.name} ON links" in compiled


def test_check_constraints_require_semantic_names():
    metadata = MetaData(naming_convention=dict(Base.metadata.naming_convention))
    with pytest.raises(InvalidRequestError, match="explicitly named"):
        Table(
            "unnamed",
            metadata,
            Column("amount", Integer),
            CheckConstraint("amount >= 0"),
        )
    named = Table(
        "named",
        metadata,
        Column("amount", Integer),
        CheckConstraint("amount >= 0", name="amount_nonnegative"),
    )
    assert "CONSTRAINT ck_named_amount_nonnegative CHECK (amount >= 0)" in str(
        CreateTable(named).compile(dialect=postgresql.dialect())
    )


def test_explicit_partial_and_expression_index_names(models):
    table = models.restaurant.__table__
    partial = Index(
        "ix_restaurants_active_name",
        table.c.name,
        unique=True,
        postgresql_where=table.c.deleted_at.is_(None),
    )
    expression = Index("ix_restaurants_lower_name", func.lower(table.c.name))
    assert partial.name == "ix_restaurants_active_name"
    assert expression.name == "ix_restaurants_lower_name"
    assert str(CreateIndex(partial).compile(dialect=postgresql.dialect())) == (
        "CREATE UNIQUE INDEX ix_restaurants_active_name ON restaurants (name) WHERE deleted_at IS NULL"
    )
    assert str(CreateIndex(expression).compile(dialect=postgresql.dialect())) == (
        "CREATE INDEX ix_restaurants_lower_name ON restaurants (lower(name))"
    )
