"""Bid submission, editing, withdrawal, ranking and revision routes."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_supplier
from app.database import get_db
from app.models.user import User
from app.schemas.bid import BidActionResult, BidCreate, BidOut, BidRevisionOut, BidUpdate
from app.services import auction_service

router = APIRouter(prefix="/rfqs/{rfq_id}/bids", tags=["bids"])


@router.post("", response_model=BidActionResult, status_code=status.HTTP_201_CREATED)
async def submit_bid(
    rfq_id: UUID,
    payload: BidCreate,
    current_user: User = Depends(require_supplier),
    db: AsyncSession = Depends(get_db),
) -> BidActionResult:
    return await auction_service.submit_bid(db, rfq_id, payload, current_user)


@router.get("", response_model=list[BidOut])
async def list_bids(
    rfq_id: UUID,
    sort_by: Literal["price", "transit"] = Query(default="price"),
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[BidOut]:
    return await auction_service.list_bids(db, rfq_id, sort_by=sort_by)


@router.get("/mine", response_model=list[BidOut])
async def list_my_bids(
    rfq_id: UUID,
    current_user: User = Depends(require_supplier),
    db: AsyncSession = Depends(get_db),
) -> list[BidOut]:
    return await auction_service.list_my_bids(db, rfq_id, current_user)


@router.put("/{bid_id}", response_model=BidActionResult)
async def update_bid(
    rfq_id: UUID,
    bid_id: UUID,
    payload: BidUpdate,
    current_user: User = Depends(require_supplier),
    db: AsyncSession = Depends(get_db),
) -> BidActionResult:
    return await auction_service.update_bid(db, rfq_id, bid_id, payload, current_user)


@router.post("/{bid_id}/withdraw", response_model=BidActionResult)
async def withdraw_bid(
    rfq_id: UUID,
    bid_id: UUID,
    current_user: User = Depends(require_supplier),
    db: AsyncSession = Depends(get_db),
) -> BidActionResult:
    return await auction_service.withdraw_bid(db, rfq_id, bid_id, current_user)


@router.get("/{bid_id}/revisions", response_model=list[BidRevisionOut])
async def list_bid_revisions(
    rfq_id: UUID,
    bid_id: UUID,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[BidRevisionOut]:
    return await auction_service.list_bid_revisions(db, rfq_id, bid_id)
