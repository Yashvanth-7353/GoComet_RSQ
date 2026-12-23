"""Core British Auction engine: bids, revisions, rankings, and auto-extension.

Every bid write (submit / edit / withdraw) runs in one database transaction
that first locks the `rfqs` row with SELECT ... FOR UPDATE. This serializes
all last-second bid activity for an RFQ, so rankings, the denormalized
summary columns, and extension decisions are always consistent.
"""

from datetime import datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.activity_log import ActivityEventType
from app.models.bid import Bid, BidRevision, BidStatus
from app.models.rfq import AuctionStatus, ExtensionTriggerType, RFQ
from app.models.user import User
from app.schemas.bid import BidActionResult, BidCreate, BidOut, BidRevisionOut, BidUpdate
from app.schemas.rfq import RFQAuctionDetailOut
from app.services.rfq_service import (
    add_activity_log,
    get_rfq_or_404,
    list_activity_logs,
    sync_time_based_statuses,
    utcnow,
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


async def _lock_active_rfq(db: AsyncSession, rfq_id: UUID) -> RFQ:
    """Lock the RFQ row FOR UPDATE and validate that bidding is allowed now."""
    rfq = await db.scalar(
        select(RFQ)
        .options(selectinload(RFQ.config))
        .where(RFQ.id == rfq_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if rfq is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="RFQ not found")

    now = utcnow()

    # Lazy auto-close: persist the terminal status, log it, then reject the bid.
    if rfq.status == AuctionStatus.ACTIVE and now >= rfq.forced_close_at:
        rfq.status = AuctionStatus.FORCE_CLOSED
        add_activity_log(
            db,
            rfq_id=rfq.id,
            event_type=ActivityEventType.AUCTION_FORCE_CLOSED,
            description="Auction automatically force-closed at the forced close time",
            metadata={"auto": True, "forced_close_at": rfq.forced_close_at.isoformat()},
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Auction has reached its forced close time",
        )
    if rfq.status == AuctionStatus.ACTIVE and now >= rfq.current_bid_close_at:
        rfq.status = AuctionStatus.CLOSED
        add_activity_log(
            db,
            rfq_id=rfq.id,
            event_type=ActivityEventType.AUCTION_CLOSED,
            description="Auction automatically closed at the bid close time",
            metadata={"auto": True, "current_bid_close_at": rfq.current_bid_close_at.isoformat()},
        )
        await db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Auction is closed")

    if rfq.status != AuctionStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Auction is not active (status: {rfq.status.value})",
        )
    if now < rfq.bid_start_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bidding has not started yet",
        )
    return rfq


async def _load_active_bids(db: AsyncSession, rfq_id: UUID) -> list[Bid]:
    """ACTIVE bids ordered for ranking: lowest total first, earliest update breaks ties."""
    stmt = (
        select(Bid)
        .where(Bid.rfq_id == rfq_id, Bid.status == BidStatus.ACTIVE)
        .order_by(Bid.total_amount.asc(), Bid.updated_at.asc(), Bid.id.asc())
    )
    return list((await db.scalars(stmt)).all())


async def _load_bid_for_update(db: AsyncSession, rfq_id: UUID, bid_id: UUID) -> Bid:
    bid = await db.scalar(
        select(Bid)
        .where(Bid.id == bid_id, Bid.rfq_id == rfq_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if bid is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid not found")
    return bid


def _ensure_supplier_owns_bid(bid: Bid, current_user: User) -> None:
    if bid.supplier_org_id != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only modify bids that belong to your organization",
        )


def _update_rfq_summary(rfq: RFQ, active_bids: list[Bid]) -> None:
    l1 = active_bids[0] if active_bids else None
    rfq.current_lowest_bid_amt = l1.total_amount if l1 is not None else None
    rfq.current_l1_supplier_id = l1.supplier_org_id if l1 is not None else None
    rfq.total_bids_count = len(active_bids)


def _evaluate_and_extend_auction(
    db: AsyncSession,
    rfq: RFQ,
    *,
    now: datetime,
    any_rank_changed: bool,
    l1_changed: bool,
    actor_user_id: UUID,
    bid_id: UUID,
    bid_revision_id: UUID | None,
) -> tuple[bool, datetime | None, datetime | None]:
    """Apply the configured trigger rule and extend the auction if it fires.

    Returns (extended, previous_close_at, new_close_at). The new close time is
    always capped at rfq.forced_close_at. Must be called while the RFQ row is
    locked by the caller's transaction.
    """
    config = rfq.config
    if not rfq.is_british_auction or config is None:
        return False, None, None

    window_start = rfq.current_bid_close_at - timedelta(minutes=config.trigger_window_minutes)
    if now < window_start:
        return False, None, None

    if config.max_extensions is not None and (rfq.extension_count or 0) >= config.max_extensions:
        return False, None, None

    if config.trigger_type == ExtensionTriggerType.BID_RECEIVED:
        should_extend = True
    elif config.trigger_type == ExtensionTriggerType.ANY_RANK_CHANGE:
        should_extend = any_rank_changed
    else:  # ExtensionTriggerType.L1_RANK_CHANGE
        should_extend = l1_changed
    if not should_extend:
        return False, None, None

    previous_close = rfq.current_bid_close_at
    candidate_close = previous_close + timedelta(minutes=config.extension_duration_mins)
    new_close = min(candidate_close, rfq.forced_close_at)
    if new_close <= previous_close:
        return False, None, None

    rfq.current_bid_close_at = new_close
    rfq.extension_count = (rfq.extension_count or 0) + 1
    capped_at_forced = candidate_close > rfq.forced_close_at

    reason = (
        f"Extended by {config.extension_duration_mins} minutes due to "
        f"{config.trigger_type.value} within the last {config.trigger_window_minutes} "
        f"minutes of the bid close time"
    )
    if capped_at_forced:
        reason += "; capped at the forced close time"

    add_activity_log(
        db,
        rfq_id=rfq.id,
        event_type=ActivityEventType.TIME_EXTENDED,
        actor_user_id=actor_user_id,
        bid_id=bid_id,
        bid_revision_id=bid_revision_id,
        trigger_type=config.trigger_type,
        previous_close_at=previous_close,
        new_close_at=new_close,
        description=reason,
        metadata={
            "trigger_window_minutes": config.trigger_window_minutes,
            "extension_duration_mins": config.extension_duration_mins,
            "max_extensions": config.max_extensions,
            "extension_number": rfq.extension_count,
            "capped_at_forced_close": capped_at_forced,
            "bid_id": str(bid_id),
        },
    )
    return True, previous_close, new_close


def _bid_out(bid: Bid, rank: int | None) -> BidOut:
    supplier_name = bid.supplier_org.name if bid.supplier_org is not None else ""
    return BidOut(
        id=bid.id,
        rfq_id=bid.rfq_id,
        rank=rank,
        rank_label=f"L{rank}" if rank is not None else None,
        supplier_org_id=bid.supplier_org_id,
        supplier_name=supplier_name,
        option_label=bid.option_label,
        status=bid.status,
        current_version=bid.current_version,
        carrier_name=bid.carrier_name,
        freight_charges=bid.freight_charges,
        origin_charges=bid.origin_charges,
        destination_charges=bid.destination_charges,
        total_amount=bid.total_amount,
        transit_time_days=bid.transit_time_days,
        quote_valid_until=bid.quote_valid_until,
        submitted_at=bid.submitted_at,
        updated_at=bid.updated_at,
        created_by=bid.created_by,
        last_updated_by=bid.last_updated_by,
    )


async def _reload_bid(db: AsyncSession, bid_id: UUID) -> Bid:
    bid = await db.scalar(
        select(Bid).options(selectinload(Bid.supplier_org)).where(Bid.id == bid_id)
    )
    if bid is None:  # pragma: no cover - defensive
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid not found")
    return bid


async def _get_existing_rfq_or_404(db: AsyncSession, rfq_id: UUID) -> None:
    exists = await db.scalar(select(RFQ.id).where(RFQ.id == rfq_id))
    if exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="RFQ not found")


# ---------------------------------------------------------------------------
# Public service functions
# ---------------------------------------------------------------------------


async def submit_bid(
    db: AsyncSession, rfq_id: UUID, payload: BidCreate, current_user: User
) -> BidActionResult:
    rfq = await _lock_active_rfq(db, rfq_id)
    now = utcnow()

    prev_active = await _load_active_bids(db, rfq_id)
    prev_order = [b.id for b in prev_active]
    prev_l1_id = prev_order[0] if prev_order else None

    bid = Bid(
        rfq_id=rfq_id,
        supplier_org_id=current_user.organization_id,
        created_by=current_user.id,
        last_updated_by=current_user.id,
        option_label=payload.option_label,
        status=BidStatus.ACTIVE,
        current_version=1,
        carrier_name=payload.carrier_name,
        freight_charges=payload.freight_charges,
        origin_charges=payload.origin_charges,
        destination_charges=payload.destination_charges,
        transit_time_days=payload.transit_time_days,
        quote_valid_until=payload.quote_valid_until,
        submitted_at=now,
        updated_at=now,
    )
    db.add(bid)
    await db.flush()
    await db.refresh(bid, attribute_names=["total_amount"])

    new_active = await _load_active_bids(db, rfq_id)
    new_order = [b.id for b in new_active]
    new_l1_id = new_order[0] if new_order else None
    any_rank_changed = new_order != prev_order
    l1_changed = new_l1_id != prev_l1_id
    rank = new_order.index(bid.id) + 1

    revision = BidRevision(
        bid_id=bid.id,
        version_number=bid.current_version,
        edited_by=current_user.id,
        option_label=bid.option_label,
        carrier_name=bid.carrier_name,
        freight_charges=bid.freight_charges,
        origin_charges=bid.origin_charges,
        destination_charges=bid.destination_charges,
        transit_time_days=bid.transit_time_days,
        quote_valid_until=bid.quote_valid_until,
        rank_after_action=rank,
        change_reason=payload.change_reason,
    )
    db.add(revision)
    await db.flush()

    extended, previous_close, new_close = _evaluate_and_extend_auction(
        db,
        rfq,
        now=now,
        any_rank_changed=any_rank_changed,
        l1_changed=l1_changed,
        actor_user_id=current_user.id,
        bid_id=bid.id,
        bid_revision_id=revision.id,
    )

    _update_rfq_summary(rfq, new_active)
    rfq.total_revisions_count = (rfq.total_revisions_count or 0) + 1
    add_activity_log(
        db,
        rfq_id=rfq_id,
        event_type=ActivityEventType.BID_SUBMITTED,
        actor_user_id=current_user.id,
        bid_id=bid.id,
        bid_revision_id=revision.id,
        description=f"Bid submitted by {current_user.organization.name}",
        metadata={
            "supplier_name": current_user.organization.name,
            "carrier_name": bid.carrier_name,
            "option_label": bid.option_label,
            "total_amount": f"{bid.total_amount:.2f}",
            "transit_time_days": bid.transit_time_days,
            "rank": rank,
            "rank_label": f"L{rank}",
            "current_version": bid.current_version,
            "change_reason": payload.change_reason,
        },
    )
    await db.commit()

    saved = await _reload_bid(db, bid.id)
    return BidActionResult(
        bid=_bid_out(saved, rank),
        rank=rank,
        rank_label=f"L{rank}",
        extended=extended,
        previous_close_at=previous_close,
        new_close_at=rfq.current_bid_close_at,
    )


async def update_bid(
    db: AsyncSession, rfq_id: UUID, bid_id: UUID, payload: BidUpdate, current_user: User
) -> BidActionResult:
    rfq = await _lock_active_rfq(db, rfq_id)
    now = utcnow()

    bid = await _load_bid_for_update(db, rfq_id, bid_id)
    _ensure_supplier_owns_bid(bid, current_user)
    if bid.status != BidStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only active bids can be edited",
        )

    prev_active = await _load_active_bids(db, rfq_id)
    prev_order = [b.id for b in prev_active]
    prev_l1_id = prev_order[0] if prev_order else None

    provided = payload.model_fields_set
    for field in (
        "option_label",
        "carrier_name",
        "freight_charges",
        "origin_charges",
        "destination_charges",
        "transit_time_days",
        "quote_valid_until",
    ):
        if field in provided:
            setattr(bid, field, getattr(payload, field))
    bid.current_version += 1
    bid.last_updated_by = current_user.id
    bid.updated_at = now
    await db.flush()
    await db.refresh(bid, attribute_names=["total_amount"])

    new_active = await _load_active_bids(db, rfq_id)
    new_order = [b.id for b in new_active]
    new_l1_id = new_order[0] if new_order else None
    any_rank_changed = new_order != prev_order
    l1_changed = new_l1_id != prev_l1_id
    rank = new_order.index(bid.id) + 1

    revision = BidRevision(
        bid_id=bid.id,
        version_number=bid.current_version,
        edited_by=current_user.id,
        option_label=bid.option_label,
        carrier_name=bid.carrier_name,
        freight_charges=bid.freight_charges,
        origin_charges=bid.origin_charges,
        destination_charges=bid.destination_charges,
        transit_time_days=bid.transit_time_days,
        quote_valid_until=bid.quote_valid_until,
        rank_after_action=rank,
        change_reason=payload.change_reason,
    )
    db.add(revision)
    await db.flush()

    extended, previous_close, new_close = _evaluate_and_extend_auction(
        db,
        rfq,
        now=now,
        any_rank_changed=any_rank_changed,
        l1_changed=l1_changed,
        actor_user_id=current_user.id,
        bid_id=bid.id,
        bid_revision_id=revision.id,
    )

    _update_rfq_summary(rfq, new_active)
    rfq.total_revisions_count = (rfq.total_revisions_count or 0) + 1
    add_activity_log(
        db,
        rfq_id=rfq_id,
        event_type=ActivityEventType.BID_UPDATED,
        actor_user_id=current_user.id,
        bid_id=bid.id,
        bid_revision_id=revision.id,
        description=f"Bid updated by {current_user.organization.name} to version {bid.current_version}",
        metadata={
            "supplier_name": current_user.organization.name,
            "carrier_name": bid.carrier_name,
            "option_label": bid.option_label,
            "total_amount": f"{bid.total_amount:.2f}",
            "transit_time_days": bid.transit_time_days,
            "rank": rank,
            "rank_label": f"L{rank}",
            "current_version": bid.current_version,
            "change_reason": payload.change_reason,
        },
    )
    await db.commit()

    saved = await _reload_bid(db, bid.id)
    return BidActionResult(
        bid=_bid_out(saved, rank),
        rank=rank,
        rank_label=f"L{rank}",
        extended=extended,
        previous_close_at=previous_close,
        new_close_at=rfq.current_bid_close_at,
    )


async def withdraw_bid(
    db: AsyncSession, rfq_id: UUID, bid_id: UUID, current_user: User
) -> BidActionResult:
    rfq = await _lock_active_rfq(db, rfq_id)
    now = utcnow()

    bid = await _load_bid_for_update(db, rfq_id, bid_id)
    _ensure_supplier_owns_bid(bid, current_user)
    if bid.status != BidStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bid has already been withdrawn",
        )

    prev_active = await _load_active_bids(db, rfq_id)
    rank_before = [b.id for b in prev_active].index(bid.id) + 1

    bid.status = BidStatus.WITHDRAWN
    bid.last_updated_by = current_user.id
    bid.updated_at = now
    await db.flush()
    await db.refresh(bid, attribute_names=["total_amount"])

    remaining_active = await _load_active_bids(db, rfq_id)
    _update_rfq_summary(rfq, remaining_active)

    add_activity_log(
        db,
        rfq_id=rfq_id,
        event_type=ActivityEventType.BID_WITHDRAWN,
        actor_user_id=current_user.id,
        bid_id=bid.id,
        description=f"Bid withdrawn by {current_user.organization.name}",
        metadata={
            "supplier_name": current_user.organization.name,
            "carrier_name": bid.carrier_name,
            "option_label": bid.option_label,
            "total_amount": f"{bid.total_amount:.2f}",
            "rank_before_withdrawal": rank_before,
        },
    )
    await db.commit()

    saved = await _reload_bid(db, bid.id)
    return BidActionResult(
        bid=_bid_out(saved, None),
        rank=None,
        rank_label=None,
        extended=False,
        previous_close_at=None,
        new_close_at=rfq.current_bid_close_at,
    )


async def list_bids(
    db: AsyncSession, rfq_id: UUID, *, sort_by: str = "price"
) -> list[BidOut]:
    await _get_existing_rfq_or_404(db, rfq_id)
    active = await _load_active_bids(db, rfq_id)
    rank_map = {b.id: idx + 1 for idx, b in enumerate(active)}

    if sort_by == "transit":
        ordered = sorted(
            active,
            key=lambda b: (b.transit_time_days, b.total_amount, b.updated_at, str(b.id)),
        )
    else:
        ordered = active

    return [_bid_out(b, rank_map.get(b.id)) for b in ordered]


async def list_my_bids(
    db: AsyncSession, rfq_id: UUID, current_user: User
) -> list[BidOut]:
    await _get_existing_rfq_or_404(db, rfq_id)
    active = await _load_active_bids(db, rfq_id)
    rank_map = {b.id: idx + 1 for idx, b in enumerate(active)}

    stmt = (
        select(Bid)
        .options(selectinload(Bid.supplier_org))
        .where(Bid.rfq_id == rfq_id, Bid.supplier_org_id == current_user.organization_id)
        .order_by(Bid.updated_at.desc(), Bid.id.desc())
    )
    rows = (await db.scalars(stmt)).all()
    return [
        _bid_out(b, rank_map.get(b.id) if b.status == BidStatus.ACTIVE else None) for b in rows
    ]


async def get_auction_detail(
    db: AsyncSession,
    rfq_id: UUID,
    *,
    sort_by: str = "price",
    activity_limit: int = 100,
) -> RFQAuctionDetailOut:
    """Auction Details page data: RFQ info, config, ranked bids, recent activity."""
    await sync_time_based_statuses(db)
    rfq = await get_rfq_or_404(db, rfq_id)
    bids = await list_bids(db, rfq_id, sort_by=sort_by)
    activity_logs = await list_activity_logs(db, rfq_id, limit=activity_limit, offset=0)

    detail = RFQAuctionDetailOut.model_validate(rfq)
    detail.bids = bids
    detail.activity_logs = activity_logs
    return detail


async def list_bid_revisions(
    db: AsyncSession, rfq_id: UUID, bid_id: UUID
) -> list[BidRevisionOut]:
    bid_exists = await db.scalar(
        select(Bid.id).where(Bid.id == bid_id, Bid.rfq_id == rfq_id)
    )
    if bid_exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid not found")

    stmt = (
        select(BidRevision)
        .where(BidRevision.bid_id == bid_id)
        .order_by(BidRevision.version_number.desc())
    )
    rows = (await db.scalars(stmt)).all()
    return [BidRevisionOut.model_validate(row) for row in rows]
