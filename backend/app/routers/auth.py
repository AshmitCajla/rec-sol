import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import User, Organization
from app.schemas import UserCreate, UserOut, LoginRequest, TokenResponse, RefreshRequest, OrgCreate
from app.auth import (
    hash_password, verify_password, create_access_token,
    create_refresh_token, decode_token, get_current_user,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse)
async def register(body: UserCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(400, "Email already registered")

    org_name = body.organization_name
    slug = org_name.lower().replace(" ", "-")
    org = Organization(name=org_name, slug=f"{slug}-{uuid.uuid4().hex[:8]}")
    db.add(org)
    await db.flush()

    user = User(
        email=body.email,
        name=body.name,
        password_hash=hash_password(body.password),
        org_id=org.id,
        role=body.role,
    )
    db.add(user)
    await db.flush()

    return TokenResponse(
        access_token=create_access_token(str(user.id), str(org.id)),
        refresh_token=create_refresh_token(str(user.id), str(org.id)),
    )


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid credentials")
    if not user.is_active:
        raise HTTPException(403, "Account deactivated")

    user.last_login_at = datetime.now(timezone.utc)
    return TokenResponse(
        access_token=create_access_token(str(user.id), str(user.org_id)),
        refresh_token=create_refresh_token(str(user.id), str(user.org_id)),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    payload = decode_token(body.refresh_token)
    if payload.get("type") != "refresh":
        raise HTTPException(401, "Invalid refresh token")
    user_id = payload["sub"]
    org_id = payload["org"]
    return TokenResponse(
        access_token=create_access_token(user_id, org_id),
        refresh_token=create_refresh_token(user_id, org_id),
    )


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user
