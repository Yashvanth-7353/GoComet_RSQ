"""RFQ and British Auction configuration ORM models."""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class AuctionStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    FORCE_CLOSED = "FORCE_CLOSED"
    CANCELLED = "CANCELLED"


class ExtensionTriggerType(str, enum.Enum):
    BID_RECEIVED = "BID_RECEIVED"
    ANY_RANK_CHANGE = "ANY_RANK_CHANGE"
    L1_RANK_CHANGE = "L1_RANK_CHANGE"


class RFQ(Base):
    __tablename__ = "rfqs"
    __table_args__ = (
        CheckConstraint("bid_start_at < initial_bid_close_at", name="chk_start_before_close"),
        CheckConstraint("forced_close_at > initial_bid_close_at", name="chk_forced_after_initial_close"),
        CheckConstraint(
            "current_bid_close_at >= initial_bid_close_at AND current_bid_close_at <= forced_close_at",
            name="chk_current_close_within_forced",
        ),
        CheckConstraint(
            "total_bids_count >= 0 AND total_revisions_count >= 0 AND extension_count >= 0",
            name="chk_non_negative_counts",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    reference_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    buyer_org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    is_british_auction: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("TRUE"), default=True
    )
    status: Mapped[AuctionStatus] = mapped_column(
        Enum(
            AuctionStatus,
            name="auction_status",
            native_enum=True,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        server_default=text("'DRAFT'"),
        default=AuctionStatus.DRAFT,
    )

    bid_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    initial_bid_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    current_bid_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    forced_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pickup_service_date: Mapped[date] = mapped_column(Date, nullable=False)

    currency: Mapped[str] = mapped_column(
        CHAR(3), nullable=False, server_default=text("'INR'"), default="INR"
    )
    current_lowest_bid_amt: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    current_l1_supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    total_bids_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    total_revisions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"), default=0
    )
    extension_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"), default=0
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    config: Mapped["AuctionConfig | None"] = relationship(
        back_populates="rfq", uselist=False, cascade="all, delete-orphan"
    )


class AuctionConfig(Base):
    __tablename__ = "auction_configs"
    __table_args__ = (
        CheckConstraint("trigger_window_minutes > 0", name="auction_configs_trigger_window_check"),
        CheckConstraint("extension_duration_mins > 0", name="auction_configs_extension_duration_check"),
        CheckConstraint(
            "max_extensions IS NULL OR max_extensions > 0", name="auction_configs_max_extensions_check"
        ),
    )

    rfq_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rfqs.id", ondelete="CASCADE"), primary_key=True
    )
    trigger_window_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    extension_duration_mins: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_type: Mapped[ExtensionTriggerType] = mapped_column(
        Enum(
            ExtensionTriggerType,
            name="extension_trigger_type",
            native_enum=True,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
    )
    max_extensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    rfq: Mapped[RFQ] = relationship(back_populates="config")
