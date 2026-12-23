"""Pydantic schemas for bids, revisions and bid action results."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from app.models.bid import BidStatus

# NUMERIC(14, 2): non-negative, at most 14 total digits and 2 decimal places.
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]

_EDITABLE_FIELDS = (
    "option_label",
    "carrier_name",
    "freight_charges",
    "origin_charges",
    "destination_charges",
    "transit_time_days",
    "quote_valid_until",
)


def _clean_optional_label(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class BidCreate(BaseModel):
    option_label: str | None = Field(default=None, max_length=100)
    carrier_name: str = Field(min_length=1, max_length=255)
    freight_charges: Money
    origin_charges: Money
    destination_charges: Money
    transit_time_days: int = Field(gt=0)
    quote_valid_until: date
    change_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("option_label")
    @classmethod
    def clean_label(cls, value: str | None) -> str | None:
        return _clean_optional_label(value)

    @field_validator("carrier_name")
    @classmethod
    def clean_carrier_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("change_reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class BidUpdate(BaseModel):
    """Partial update. At least one quote field must be provided."""

    option_label: str | None = Field(default=None, max_length=100)
    carrier_name: str | None = Field(default=None, min_length=1, max_length=255)
    freight_charges: Money | None = None
    origin_charges: Money | None = None
    destination_charges: Money | None = None
    transit_time_days: int | None = Field(default=None, gt=0)
    quote_valid_until: date | None = None
    change_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("option_label")
    @classmethod
    def clean_label(cls, value: str | None) -> str | None:
        return _clean_optional_label(value)

    @field_validator("carrier_name")
    @classmethod
    def clean_carrier_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("change_reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def validate_provided_fields(self) -> "BidUpdate":
        provided = self.model_fields_set & set(_EDITABLE_FIELDS)
        if not provided:
            raise ValueError("At least one bid field must be provided to update")
        for field in _EDITABLE_FIELDS:
            if field == "option_label":
                continue  # option_label may be explicitly nulled to clear it
            if field in provided and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class BidOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rfq_id: UUID
    rank: int | None
    rank_label: str | None
    supplier_org_id: UUID
    supplier_name: str
    option_label: str | None
    status: BidStatus
    current_version: int
    carrier_name: str
    freight_charges: Decimal
    origin_charges: Decimal
    destination_charges: Decimal
    total_amount: Decimal
    transit_time_days: int
    quote_valid_until: date
    submitted_at: datetime
    updated_at: datetime
    created_by: UUID
    last_updated_by: UUID

    @field_serializer("freight_charges", "origin_charges", "destination_charges", "total_amount")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.2f}"


class BidActionResult(BaseModel):
    """Response for submit, edit and withdraw actions."""

    bid: BidOut
    rank: int | None
    rank_label: str | None
    extended: bool
    previous_close_at: datetime | None
    new_close_at: datetime | None


class BidRevisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    bid_id: UUID
    version_number: int
    edited_by: UUID
    option_label: str | None
    carrier_name: str
    freight_charges: Decimal
    origin_charges: Decimal
    destination_charges: Decimal
    total_amount: Decimal
    transit_time_days: int
    quote_valid_until: date
    rank_after_action: int | None
    change_reason: str | None
    created_at: datetime

    @field_serializer("freight_charges", "origin_charges", "destination_charges", "total_amount")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.2f}"
