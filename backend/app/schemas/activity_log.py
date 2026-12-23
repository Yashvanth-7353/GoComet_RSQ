"""Pydantic schema for the unified auction activity log."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.activity_log import ActivityEventType
from app.models.rfq import ExtensionTriggerType


class ActivityLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rfq_id: UUID
    event_type: ActivityEventType
    actor_user_id: UUID | None
    bid_id: UUID | None
    bid_revision_id: UUID | None
    trigger_type: ExtensionTriggerType | None
    previous_close_at: datetime | None
    new_close_at: datetime | None
    description: str
    # The ORM attribute is named "meta" because "metadata" is reserved by SQLAlchemy.
    metadata: dict = Field(default_factory=dict, validation_alias="meta")
    created_at: datetime
