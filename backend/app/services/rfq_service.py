"""RFQ creation, listing, status transitions and activity log business logic."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import case, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.activity_log import ActivityEventType, AuctionActivityLog
from app.models.rfq import AuctionConfig, AuctionStatus, ExtensionTriggerType, RFQ
from app.models.user import User
from app.schemas.activity_log import ActivityLogOut
from app.schemas.rfq import RFQCreate, RFQDetailOut, RFQListOut

# Order used by the Auction Listing page: live auctions first, then upcoming/draft,
# then finished ones.
_STATUS_PRIORITY: dict[AuctionStatus, int] = {
    AuctionStatus.ACTIVE: 1,
    AuctionStatus.SCHEDULED: 2,
    AuctionStatus.DRAFT: 3,
    AuctionStatus.CLOSED: 4,
    AuctionStatus.FORCE_CLOSED: 5,
    AuctionStatus.CANCELLED: 6,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def add_activity_log(
    db: AsyncSession,
    *,
    rfq_id: UUID,
    event_type: ActivityEventType,
    description: str,
    actor_user_id: UUID | None = None,
    bid_id: UUID | None = None,
    bid_revision_id: UUID | None = None,
    trigger_type: ExtensionTriggerType | None = None,
    previous_close_at: datetime | None = None,
    new_close_at: datetime | None = None,
    metadata: dict | None = None,
) -> AuctionActivityLog:
    log = AuctionActivityLog(
        rfq_id=rfq_id,
        event_type=event_type,
        actor_user_id=actor_user_id,
        bid_id=bid_id,
        bid_revision_id=bid_revision_id,
        trigger_type=trigger_type,
        previous_close_at=previous_close_at,
        new_close_at=new_close_at,
        description=description,
        meta=metadata or {},
    )
    db.add(log)
    return log


async def _get_rfq(db: AsyncSession, rfq_id: UUID, *, lock: bool = False) -> RFQ | None:
    stmt = select(RFQ).options(selectinload(RFQ.config)).where(RFQ.id == rfq_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(stmt)


async def get_rfq_or_404(db: AsyncSession, rfq_id: UUID, *, lock: bool = False) -> RFQ:
    rfq = await _get_rfq(db, rfq_id, lock=lock)
    if rfq is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="RFQ not found")
    return rfq


def ensure_buyer_owner(rfq: RFQ, current_user: User) -> None:
    if rfq.buyer_org_id != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the buyer organization that owns this RFQ can perform this action",
        )


async def sync_time_based_statuses(db: AsyncSession) -> None:
    """Move ACTIVE auctions past their close time to CLOSED or FORCE_CLOSED.

    Called lazily by read endpoints so the listing never shows a stale ACTIVE
    auction after its close time has passed.
    """
    now = utcnow()
    active_past_close = (
        await db.scalars(
            select(RFQ)
            .where(RFQ.status == AuctionStatus.ACTIVE, RFQ.current_bid_close_at <= now)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).all()
    if not active_past_close:
        return

    for rfq in active_past_close:
        if now >= rfq.forced_close_at:
            rfq.status = AuctionStatus.FORCE_CLOSED
            add_activity_log(
                db,
                rfq_id=rfq.id,
                event_type=ActivityEventType.AUCTION_FORCE_CLOSED,
                description="Auction automatically force-closed at the forced close time",
                metadata={"auto": True, "forced_close_at": rfq.forced_close_at.isoformat()},
            )
        else:
            rfq.status = AuctionStatus.CLOSED
            add_activity_log(
                db,
                rfq_id=rfq.id,
                event_type=ActivityEventType.AUCTION_CLOSED,
                description="Auction automatically closed at the bid close time",
                metadata={"auto": True, "current_bid_close_at": rfq.current_bid_close_at.isoformat()},
            )
    await db.commit()


async def create_rfq(db: AsyncSession, payload: RFQCreate, current_user: User) -> RFQDetailOut:
    rfq = RFQ(
        reference_id=payload.reference_id,
        title=payload.title,
        buyer_org_id=current_user.organization_id,
        created_by=current_user.id,
        is_british_auction=payload.is_british_auction,
        status=AuctionStatus.DRAFT,
        bid_start_at=payload.bid_start_at,
        initial_bid_close_at=payload.initial_bid_close_at,
        current_bid_close_at=payload.initial_bid_close_at,
        forced_close_at=payload.forced_close_at,
        pickup_service_date=payload.pickup_service_date,
        currency=payload.currency,
    )
    if payload.config is not None:
        rfq.config = AuctionConfig(
            trigger_window_minutes=payload.config.trigger_window_minutes,
            extension_duration_mins=payload.config.extension_duration_mins,
            trigger_type=payload.config.trigger_type,
            max_extensions=payload.config.max_extensions,
        )
    db.add(rfq)

    try:
        await db.flush()
        add_activity_log(
            db,
            rfq_id=rfq.id,
            event_type=ActivityEventType.AUCTION_CREATED,
            actor_user_id=current_user.id,
            description=f"RFQ {rfq.reference_id} created",
            metadata={
                "reference_id": rfq.reference_id,
                "is_british_auction": rfq.is_british_auction,
                "trigger_type": payload.config.trigger_type.value if payload.config else None,
            },
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An RFQ with this reference_id already exists",
        ) from exc

    created = await get_rfq_or_404(db, rfq.id)
    return RFQDetailOut.model_validate(created)


async def list_rfqs(
    db: AsyncSession,
    *,
    status_filter: AuctionStatus | None,
    is_british_auction: bool,
) -> list[RFQListOut]:
    await sync_time_based_statuses(db)

    priority = case(_STATUS_PRIORITY, value=RFQ.status, else_=99)
    stmt = (
        select(RFQ)
        .where(RFQ.is_british_auction == is_british_auction)
        .order_by(priority.asc(), RFQ.current_bid_close_at.asc())
    )
    if status_filter is not None:
        stmt = stmt.where(RFQ.status == status_filter)

    rows = (await db.scalars(stmt)).all()
    return [RFQListOut.model_validate(row) for row in rows]


async def get_rfq_detail(db: AsyncSession, rfq_id: UUID) -> RFQDetailOut:
    await sync_time_based_statuses(db)
    rfq = await get_rfq_or_404(db, rfq_id)
    return RFQDetailOut.model_validate(rfq)


async def activate_rfq(db: AsyncSession, rfq_id: UUID, current_user: User) -> RFQDetailOut:
    rfq = await get_rfq_or_404(db, rfq_id, lock=True)
    ensure_buyer_owner(rfq, current_user)

    if rfq.status not in (AuctionStatus.DRAFT, AuctionStatus.SCHEDULED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only DRAFT or SCHEDULED auctions can be activated (current status: {rfq.status.value})",
        )
    now = utcnow()
    if now >= min(rfq.current_bid_close_at, rfq.forced_close_at):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot activate an auction after its close time has passed",
        )

    rfq.status = AuctionStatus.ACTIVE
    add_activity_log(
        db,
        rfq_id=rfq.id,
        event_type=ActivityEventType.AUCTION_STARTED,
        actor_user_id=current_user.id,
        description=f"Auction {rfq.reference_id} activated",
    )
    await db.commit()

    updated = await get_rfq_or_404(db, rfq.id)
    return RFQDetailOut.model_validate(updated)


async def close_rfq(
    db: AsyncSession, rfq_id: UUID, current_user: User, *, force: bool = False
) -> RFQDetailOut:
    rfq = await get_rfq_or_404(db, rfq_id, lock=True)
    ensure_buyer_owner(rfq, current_user)

    if rfq.status != AuctionStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only an ACTIVE auction can be closed (current status: {rfq.status.value})",
        )

    now = utcnow()
    if force or now >= rfq.forced_close_at:
        rfq.status = AuctionStatus.FORCE_CLOSED
        add_activity_log(
            db,
            rfq_id=rfq.id,
            event_type=ActivityEventType.AUCTION_FORCE_CLOSED,
            actor_user_id=current_user.id,
            description="Auction force-closed by buyer",
            metadata={"force": force},
        )
    else:
        rfq.status = AuctionStatus.CLOSED
        add_activity_log(
            db,
            rfq_id=rfq.id,
            event_type=ActivityEventType.AUCTION_CLOSED,
            actor_user_id=current_user.id,
            description="Auction closed by buyer",
        )
    await db.commit()

    updated = await get_rfq_or_404(db, rfq.id)
    return RFQDetailOut.model_validate(updated)


async def list_activity_logs(
    db: AsyncSession, rfq_id: UUID, *, limit: int = 50, offset: int = 0
) -> list[ActivityLogOut]:
    exists = await db.scalar(select(RFQ.id).where(RFQ.id == rfq_id))
    if exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="RFQ not found")

    stmt = (
        select(AuctionActivityLog)
        .where(AuctionActivityLog.rfq_id == rfq_id)
        .order_by(AuctionActivityLog.created_at.desc(), AuctionActivityLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.scalars(stmt)).all()
    return [ActivityLogOut.model_validate(row) for row in rows]
