"""Recruiter authentication.

Access tokens are short-lived bearer tokens the frontend keeps in memory only. Refresh tokens live in an httpOnly,
path-scoped cookie (also returned in the body of login and of body-mode refresh, for non-browser API clients;
never in the body of a cookie refresh, so page scripts cannot read it). Using the cookie requires the
X-Requested-With header, which forces a CORS preflight so other sites cannot trigger a refresh. Every token carries
the user's token_version: logout-everywhere, deactivation and role changes revoke all of them at once.
"""
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import User, Organization, UserRole, TeamInvitation, AuditLog
from app.schemas import UserCreate, UserOut, LoginRequest, TokenResponse
from app.ratelimit import rate_limit, hit, count
from app import refresh_tokens
from app.config import get_settings
from app.auth import (
    make_password_hash, check_password, create_access_token, create_refresh_token, decode_token, get_current_user,
    hash_token, set_refresh_cookie, clear_refresh_cookie, REFRESH_COOKIE,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _issue(response: Response, user: User) -> TokenResponse:
    tv = user.token_version or 0
    refresh = create_refresh_token(str(user.id), str(user.org_id), tv)
    set_refresh_cookie(response, refresh)
    return TokenResponse(access_token=create_access_token(str(user.id), str(user.org_id), tv), refresh_token=refresh)


@router.post("/register", response_model=TokenResponse, dependencies=[Depends(rate_limit("register", 5, 300))])
async def register(body: UserCreate, response: Response, db: AsyncSession = Depends(get_db)):
    """Creates a NEW organisation with this user as its admin. Colleagues join through team invitations."""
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

    user = User(email=body.email, name=body.name, password_hash=await make_password_hash(body.password), org_id=org.id,
                role=UserRole.ADMIN, token_version=0)
    db.add(user)
    await db.flush()
    return _issue(response, user)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(rate_limit("login", 10))])
async def login(body: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    email = body.email.strip().lower()
    # Per-account limit: stops password guessing spread across many IPs. Counted for unknown emails too,
    # so the response does not reveal whether an account exists.
    fail_key, window = f"login_fail:{hash_token(email)}", 900
    if await count(fail_key, window) >= get_settings().login_failures_per_account:
        raise HTTPException(429, "Too many failed attempts for this account. Try again in 15 minutes.",
                            headers={"Retry-After": str(window)})
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not await check_password(body.password, user.password_hash if user else None):
        await hit(fail_key, 1 << 30, window)
        raise HTTPException(401, "Invalid credentials")
    if not user.is_active:
        raise HTTPException(403, "Account deactivated")

    user.last_login_at = datetime.now(timezone.utc)
    return _issue(response, user)


class RefreshBody(BaseModel):
    refresh_token: str | None = None


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(rate_limit("refresh", 30))])
async def refresh(request: Request, response: Response, body: RefreshBody | None = None,
                  db: AsyncSession = Depends(get_db)):
    token = body.refresh_token if body and body.refresh_token else None
    from_cookie = token is None
    if from_cookie:
        token = request.cookies.get(REFRESH_COOKIE)
        if token is None:
            raise HTTPException(401, "Not signed in")
        if request.headers.get("x-requested-with") != "rec-sol":
            raise HTTPException(403, "Missing X-Requested-With header")
    payload = decode_token(token)
    if payload.get("type") != "refresh":
        raise HTTPException(401, "Invalid refresh token")
    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError):
        raise HTTPException(401, "Invalid refresh token")
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user or not user.is_active:
        clear_refresh_cookie(response)
        raise HTTPException(401, "User not found or inactive")
    if payload.get("tv", 0) != (user.token_version or 0):
        clear_refresh_cookie(response)
        raise HTTPException(401, "Session expired")
    state = await refresh_tokens.consume(payload)
    if state == "revoked":
        clear_refresh_cookie(response)
        raise HTTPException(401, "Signed out")
    if state == "reused":
        # An already-rotated refresh token came back: someone holds a copy. End every session of this user.
        user.token_version = (user.token_version or 0) + 1
        db.add(AuditLog(org_id=user.org_id, user_id=user.id, action="refresh_token_reuse_detected",
                        target_type="user", target_id=user.id))
        await db.commit()
        clear_refresh_cookie(response)
        raise HTTPException(401, "Session expired. Please sign in again.")
    issued = _issue(response, user)
    if from_cookie:
        # A script on the page can trigger a cookie refresh but must never be able to read the refresh token.
        issued.refresh_token = None
    return issued


@router.post("/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        try:
            payload = decode_token(token)
            if payload.get("type") == "refresh":
                await refresh_tokens.revoke(payload)  # a copy of this cookie stops working too
        except HTTPException:
            pass  # expired or malformed: nothing to revoke
    clear_refresh_cookie(response)
    return {"status": "signed_out"}


@router.post("/logout-all")
async def logout_all(response: Response, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Revoke every session of this user, on every device."""
    user.token_version = (user.token_version or 0) + 1
    db.add(AuditLog(org_id=user.org_id, user_id=user.id, action="user_sessions_revoked", target_type="user",
                    target_id=user.id))
    clear_refresh_cookie(response)
    return {"status": "signed_out_everywhere"}


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user


# ---------- team invitations (accepting) ----------

async def _invitation(db: AsyncSession, token: str) -> TeamInvitation:
    inv = (await db.execute(select(TeamInvitation).where(TeamInvitation.token_hash == hash_token(token)))).scalar_one_or_none()
    if inv is None or inv.revoked_at is not None or inv.accepted_at is not None:
        raise HTTPException(404, "This invitation is not valid. Ask your admin for a new one.")
    if inv.expires_at < datetime.now(timezone.utc):
        raise HTTPException(410, "This invitation has expired. Ask your admin for a new one.")
    return inv


@router.get("/team-invite/{token}", dependencies=[Depends(rate_limit("team_invite_lookup", 30))])
async def team_invite(token: str, db: AsyncSession = Depends(get_db)):
    inv = await _invitation(db, token)
    org = (await db.execute(select(Organization).where(Organization.id == inv.org_id))).scalar_one()
    return {"organization": org.name, "email": inv.email, "role": inv.role.value}


class AcceptInvite(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=200)


@router.post("/team-invite/{token}/accept", response_model=TokenResponse,
             dependencies=[Depends(rate_limit("team_invite_accept", 10))])
async def accept_team_invite(token: str, body: AcceptInvite, response: Response, db: AsyncSession = Depends(get_db)):
    inv = await _invitation(db, token)
    if (await db.execute(select(User).where(User.email == inv.email))).scalar_one_or_none():
        raise HTTPException(409, "An account with this email already exists")
    user = User(email=inv.email, name=body.name.strip(), password_hash=await make_password_hash(body.password), org_id=inv.org_id,
                role=inv.role, token_version=0)
    db.add(user)
    inv.accepted_at = datetime.now(timezone.utc)
    await db.flush()
    db.add(AuditLog(org_id=inv.org_id, user_id=user.id, action="team_invitation_accepted", target_type="user",
                    target_id=user.id, meta={"role": inv.role.value}))
    return _issue(response, user)
