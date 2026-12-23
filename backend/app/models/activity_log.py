"""Auction activity log (unified audit trail) ORM model."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.rfq import ExtensionTriggerType


class ActivityEventType(str, enum.Enum):
    AUCTION_CREATED = "AUCTION_CREATED"
    AUCTION_STARTED = "AUCTION_STARTED"
    BID_SUBMITTED = "BID_SUBMITTED"
    BID_UPDATED = "BID_UPDATED"
    BID_WITHDRAWN = "BID_WITHDRAWN"
    TIME_EXTENDED = "TIME_EXTENDED"
    AUCTION_CLOSED = "AUCTION_CLOSED"
    AUCTION_FORCE_CLOSED = "AUCTION_FORCE_CLOSED"


class AuctionActivityLog(Base):
    __tablename__ = "auction_activity_logs"
    __table_args__ = (
        CheckConstraint(
            "event_type <> 'TIME_EXTENDED' OR "
            "(previous_close_at IS NOT NULL AND new_close_at IS NOT NULL "
            "AND new_close_at > previous_close_at)",
            name="chk_extension_timestamps",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    rfq_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rfqs.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[ActivityEventType] = mapped_column(
        Enum(
            ActivityEventType,
            name="activity_event_type",
            native_enum=True,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    bid_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bids.id", ondelete="SET NULL"), nullable=True
    )
    bid_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bid_revisions.id", ondelete="SET NULL"), nullable=True
    )

    trigger_type: Mapped[ExtensionTriggerType | None] = mapped_column(
        Enum(
            ExtensionTriggerType,
            name="extension_trigger_type",
            native_enum=True,
            create_type=False,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=True,
    )
    previous_close_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    new_close_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    description: Mapped[str] = mapped_column(Text, nullable=False)
    # "metadata" is reserved on SQLAlchemy declarative classes; map via attribute alias.
    meta: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
