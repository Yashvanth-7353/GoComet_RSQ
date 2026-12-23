"""Bid and immutable bid revision ORM models."""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.user import Organization


class BidStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    WITHDRAWN = "WITHDRAWN"


class Bid(Base):
    __tablename__ = "bids"
    __table_args__ = (
        CheckConstraint("current_version >= 1", name="bids_current_version_check"),
        CheckConstraint("freight_charges >= 0", name="bids_freight_charges_check"),
        CheckConstraint("origin_charges >= 0", name="bids_origin_charges_check"),
        CheckConstraint("destination_charges >= 0", name="bids_destination_charges_check"),
        CheckConstraint("transit_time_days > 0", name="bids_transit_time_days_check"),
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
    supplier_org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    last_updated_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    option_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[BidStatus] = mapped_column(
        Enum(
            BidStatus,
            name="bid_status",
            native_enum=True,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        server_default=text("'ACTIVE'"),
        default=BidStatus.ACTIVE,
    )
    current_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1"), default=1
    )

    carrier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    freight_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    origin_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    destination_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        Computed("freight_charges + origin_charges + destination_charges", persisted=True),
        nullable=False,
    )

    transit_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_valid_until: Mapped[date] = mapped_column(Date, nullable=False)

    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    supplier_org: Mapped[Organization] = relationship(lazy="selectin")


class BidRevision(Base):
    __tablename__ = "bid_revisions"
    __table_args__ = (
        UniqueConstraint("bid_id", "version_number", name="uq_bid_version"),
        CheckConstraint("version_number >= 1", name="bid_revisions_version_number_check"),
        CheckConstraint("freight_charges >= 0", name="bid_revisions_freight_charges_check"),
        CheckConstraint("origin_charges >= 0", name="bid_revisions_origin_charges_check"),
        CheckConstraint("destination_charges >= 0", name="bid_revisions_destination_charges_check"),
        CheckConstraint("transit_time_days > 0", name="bid_revisions_transit_time_days_check"),
        CheckConstraint(
            "rank_after_action IS NULL OR rank_after_action > 0",
            name="bid_revisions_rank_after_action_check",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    bid_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bids.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    edited_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    option_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    carrier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    freight_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    origin_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    destination_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        Computed("freight_charges + origin_charges + destination_charges", persisted=True),
        nullable=False,
    )
    transit_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_valid_until: Mapped[date] = mapped_column(Date, nullable=False)

    rank_after_action: Mapped[int | None] = mapped_column(Integer, nullable=True)
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
