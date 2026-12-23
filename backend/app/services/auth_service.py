"""Registration and login business logic."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from fastapi import HTTPException, status

from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import Organization, User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut


async def _load_user(db: AsyncSession, user_id) -> User | None:
    return await db.scalar(
        select(User).options(selectinload(User.organization)).where(User.id == user_id)
    )


async def register_user(db: AsyncSession, payload: RegisterRequest) -> TokenResponse:
    existing = await db.scalar(select(User).where(User.email == str(payload.email)))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")

    if payload.organization_id is not None:
        organization = await db.get(Organization, payload.organization_id)
        if organization is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
        if organization.org_type != payload.role.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User role does not match the organization type",
            )
    else:
        organization = Organization(
            name=str(payload.organization_name),
            org_type=payload.role.value,
        )
        db.add(organization)
        await db.flush()

    user = User(
        organization_id=organization.id,
        full_name=str(payload.full_name),
        email=str(payload.email),
        password_hash=hash_password(payload.password),
        role=payload.role,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        ) from exc

    created = await _load_user(db, user.id)
    if created is None:  # pragma: no cover - defensive
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="User creation failed")

    token = create_access_token(created.id)
    return TokenResponse(access_token=token, user=UserOut.model_validate(created))


async def login_user(db: AsyncSession, payload: LoginRequest) -> TokenResponse:
    user = await db.scalar(
        select(User).options(selectinload(User.organization)).where(User.email == str(payload.email))
    )
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive")

    token = create_access_token(user.id)
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))
