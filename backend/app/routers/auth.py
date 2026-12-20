import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import User, Organization, UserRole
from app.schemas import UserCreate, UserOut, LoginRequest, TokenResponse, RefreshRequest, OrgCreate
from app.ratelimit import rate_limit, hit, count
from app.config import get_settings
from app.auth import (
    hash_password, verify_password, create_access_token,
    create_refresh_token, decode_token, get_current_user, hash_token,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse, dependencies=[Depends(rate_limit("register", 5, 300))])
async def register(body: UserCreate, db: AsyncSession = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    body.email = body.email.strip().lower()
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
        role=UserRole.ADMIN,
    )
    db.add(user)
    await db.flush()

    return TokenResponse(
        access_token=create_access_token(str(user.id), str(org.id)),
        refresh_token=create_refresh_token(str(user.id), str(org.id)),
    )


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(rate_limit("login", 10))])
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    email = body.email.strip().lower()
    # Per-account limit: stops password guessing spread across many IPs. Counted for unknown emails too,
    # so the response does not reveal whether an account exists.
    fail_key, window = f"login_fail:{hash_token(email)}", 900
    if await count(fail_key, window) >= get_settings().login_failures_per_account:
        raise HTTPException(429, "Too many failed attempts for this account. Try again in 15 minutes.",
                            headers={"Retry-After": str(window)})
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user or not verify_password(body.password, user.password_hash):
        await hit(fail_key, 1 << 30, window)
        raise HTTPException(401, "Invalid credentials")
    if not user.is_active:
        raise HTTPException(403, "Account deactivated")

    user.last_login_at = datetime.now(timezone.utc)
    return TokenResponse(
        access_token=create_access_token(str(user.id), str(user.org_id)),
        refresh_token=create_refresh_token(str(user.id), str(user.org_id)),
    )


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(rate_limit("refresh", 30))])
async def refresh(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    payload = decode_token(body.refresh_token)
    if payload.get("type") != "refresh":
        raise HTTPException(401, "Invalid refresh token")
    user = (await db.execute(select(User).where(User.id == uuid.UUID(payload["sub"])))).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(401, "User not found or inactive")
    return TokenResponse(
        access_token=create_access_token(str(user.id), str(user.org_id)),
        refresh_token=create_refresh_token(str(user.id), str(user.org_id)),
    )


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user
