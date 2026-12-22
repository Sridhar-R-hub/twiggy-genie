"""Dataset ingestion provenance and audit model."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class IngestionBatch(Base):
    """Track versioned and idempotent dataset imports."""

    __tablename__ = "ingestion_batches"

    __table_args__ = (
        UniqueConstraint(
            "source_name",
            "source_version",
            "manifest_hash",
            name="uq_ingestion_batches_source_manifest",
        ),
        CheckConstraint(
            "status IN ('loading', 'complete', 'failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "restaurant_count >= 0",
            name="restaurant_count_nonnegative",
        ),
        CheckConstraint(
            "dish_count >= 0",
            name="dish_count_nonnegative",
        ),
        CheckConstraint(
            "intent_count >= 0",
            name="intent_count_nonnegative",
        ),
        CheckConstraint(
            "manifest_hash ~ '^[0-9a-f]{64}$'",
            name="valid_manifest_hash",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at",
            name="valid_completion_time",
        ),
        CheckConstraint(
            "(status = 'loading' AND completed_at IS NULL) OR "
            "(status IN ('complete', 'failed') "
            "AND completed_at IS NOT NULL)",
            name="valid_status_completion",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    source_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    source_version: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    manifest_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    manifest: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="loading",
        server_default=text("'loading'"),
    )

    restaurant_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    dish_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    intent_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    error_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
