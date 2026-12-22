"""Composable ORM columns; services explicitly own actors and deletion policy."""

from datetime import datetime
from uuid import UUID, uuid7

from sqlalchemy import DateTime, ForeignKey, MetaData, Uuid, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# CHECK constraints require explicit semantic names. Partial and expression
# indexes may supply explicit names to distinguish their predicates/expressions.
NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": ("fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s"),
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}


class Base(DeclarativeBase):
    """Share metadata without imposing columns on concrete models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUIDPrimaryKeyMixin:
    """Generate UUIDv7 identifiers in Python when SQLAlchemy inserts a row."""

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid7
    )


class CreatedAtMixin:
    """Let PostgreSQL timestamp creation at the start of the INSERT statement."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.statement_timestamp(),
    )


class TimestampMixin(CreatedAtMixin):
    """Track creation and SQLAlchemy-issued updates using PostgreSQL time.

    onupdate applies when SQLAlchemy emits an UPDATE without an explicit value.
    It is not a database trigger and does not cover independent raw SQL writes.
    """

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.statement_timestamp(),
        onupdate=func.statement_timestamp(),
    )


class AuditMixin:
    """Creation and last modification attribution, not complete audit history.

    Services supply actors explicitly. Null is permitted for authorized system
    operations and initial account creation. RESTRICT preserves referenced users.
    """

    created_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    updated_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )


class SoftDeleteMixin:
    """Optional deletion markers, without changing delete or query behavior.

    Services must keep deleted_by null whenever deleted_at is null. They own
    deletion, restoration and actor population; repositories own visibility.
    Query active records using deleted_at.is_(None), not the Python property.
    """

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    @property
    def is_deleted(self) -> bool:
        """Inspect deletion state on a loaded Python instance."""
        return self.deleted_at is not None
