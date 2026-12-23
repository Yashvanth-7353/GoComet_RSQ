"""RFQ and British Auction routes."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_buyer
from app.database import get_db
from app.models.rfq import AuctionStatus
from app.models.user import User
from app.schemas.activity_log import ActivityLogOut
from app.schemas.rfq import RFQCreate, RFQDetailOut, RFQAuctionDetailOut, RFQListOut
from app.services import auction_service, rfq_service

router = APIRouter(prefix="/rfqs", tags=["rfqs"])


@router.post("", response_model=RFQDetailOut, status_code=status.HTTP_201_CREATED)
async def create_rfq(
    payload: RFQCreate,
    current_user: User = Depends(require_buyer),
    db: AsyncSession = Depends(get_db),
) -> RFQDetailOut:
    return await rfq_service.create_rfq(db, payload, current_user)


@router.get("", response_model=list[RFQListOut])
async def list_rfqs(
    status_filter: AuctionStatus | None = Query(default=None, alias="status"),
    is_british_auction: bool = Query(default=True),
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[RFQListOut]:
    return await rfq_service.list_rfqs(
        db, status_filter=status_filter, is_british_auction=is_british_auction
    )


@router.get("/{rfq_id}", response_model=RFQAuctionDetailOut)
async def get_rfq(
    rfq_id: UUID,
    sort_by: Literal["price", "transit"] = Query(default="price"),
    activity_limit: int = Query(default=100, ge=1, le=500),
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RFQAuctionDetailOut:
    return await auction_service.get_auction_detail(
        db, rfq_id, sort_by=sort_by, activity_limit=activity_limit
    )


@router.post("/{rfq_id}/activate", response_model=RFQDetailOut)
async def activate_rfq(
    rfq_id: UUID,
    current_user: User = Depends(require_buyer),
    db: AsyncSession = Depends(get_db),
) -> RFQDetailOut:
    return await rfq_service.activate_rfq(db, rfq_id, current_user)


@router.post("/{rfq_id}/close", response_model=RFQDetailOut)
async def close_rfq(
    rfq_id: UUID,
    force: bool = Query(default=False, description="Force-close the auction immediately"),
    current_user: User = Depends(require_buyer),
    db: AsyncSession = Depends(get_db),
) -> RFQDetailOut:
    return await rfq_service.close_rfq(db, rfq_id, current_user, force=force)


@router.get("/{rfq_id}/activity-logs", response_model=list[ActivityLogOut])
async def list_activity_logs(
    rfq_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ActivityLogOut]:
    return await rfq_service.list_activity_logs(db, rfq_id, limit=limit, offset=offset)
