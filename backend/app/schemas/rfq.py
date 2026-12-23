"""Pydantic schemas for RFQs and British Auction configuration."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from app.models.rfq import AuctionStatus, ExtensionTriggerType
from app.schemas.activity_log import ActivityLogOut
from app.schemas.bid import BidOut


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("must include a timezone (for example, 2026-12-23T10:00:00Z)")
    return value.astimezone(timezone.utc)


class AuctionConfigCreate(BaseModel):
    trigger_window_minutes: int = Field(gt=0, description="X minutes: trigger window before close")
    extension_duration_mins: int = Field(gt=0, description="Y minutes: extension added per trigger")
    trigger_type: ExtensionTriggerType
    max_extensions: int | None = Field(default=None, gt=0)


class AuctionConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rfq_id: UUID
    trigger_window_minutes: int
    extension_duration_mins: int
    trigger_type: ExtensionTriggerType
    max_extensions: int | None
    created_at: datetime
    updated_at: datetime


class RFQCreate(BaseModel):
    reference_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    is_british_auction: bool = True
    bid_start_at: datetime
    initial_bid_close_at: datetime
    forced_close_at: datetime
    pickup_service_date: date
    currency: str = Field(default="INR", min_length=3, max_length=3)
    config: AuctionConfigCreate | None = None

    @field_validator("reference_id", "title")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        value = value.strip().upper()
        if len(value) != 3 or not value.isalpha():
            raise ValueError("must be a 3-letter ISO currency code, for example INR")
        return value

    @field_validator("bid_start_at", "initial_bid_close_at", "forced_close_at")
    @classmethod
    def normalize_datetimes(cls, value: datetime) -> datetime:
        return _require_utc(value)

    @model_validator(mode="after")
    def validate_schedule_and_config(self) -> "RFQCreate":
        if self.bid_start_at >= self.initial_bid_close_at:
            raise ValueError("bid_start_at must be earlier than initial_bid_close_at")
        if self.forced_close_at <= self.initial_bid_close_at:
            raise ValueError("forced_close_at must be later than initial_bid_close_at")
        if self.is_british_auction and self.config is None:
            raise ValueError("config is required when is_british_auction is true")
        if not self.is_british_auction and self.config is not None:
            raise ValueError("config is only allowed when is_british_auction is true")
        return self


class RFQListOut(BaseModel):
    """Auction Listing row: summary fields with no joins."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference_id: str
    title: str
    buyer_org_id: UUID
    created_by: UUID
    is_british_auction: bool
    status: AuctionStatus
    bid_start_at: datetime
    initial_bid_close_at: datetime
    current_bid_close_at: datetime
    forced_close_at: datetime
    pickup_service_date: date
    currency: str
    current_lowest_bid_amt: Decimal | None
    current_l1_supplier_id: UUID | None
    total_bids_count: int
    total_revisions_count: int
    extension_count: int
    created_at: datetime
    updated_at: datetime

    @field_serializer("current_lowest_bid_amt")
    def serialize_lowest_bid(self, value: Decimal | None) -> str | None:
        return None if value is None else f"{value:.2f}"


class RFQDetailOut(RFQListOut):
    """RFQ fields plus British Auction configuration."""

    config: AuctionConfigOut | None = None


class RFQAuctionDetailOut(RFQDetailOut):
    """Auction Details page: RFQ info, config, ranked active bids, activity logs."""

    bids: list[BidOut] = Field(default_factory=list)
    activity_logs: list[ActivityLogOut] = Field(default_factory=list)
