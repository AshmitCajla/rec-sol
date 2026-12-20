import asyncio
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import bcrypt
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import get_settings
from app.database import get_db
from app.models import User, Candidate, Interview, AuditLog

security = HTTPBearer()
BCRYPT_ROUNDS = 12


def _pw_bytes(password: str) -> bytes:
    # bcrypt only reads the first 72 bytes. passlib (used before) truncated silently; bcrypt>=5 raises instead.
    # Truncating here keeps every existing hash valid.
    return password.encode("utf-8")[:72]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_pw_bytes(plain), hashed.encode())
    except (ValueError, TypeError):
        return False


# Checked when the email is unknown, so a failed login takes as long whether or not the account exists.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


async def check_password(plain: str, hashed: str | None) -> bool:
    """bcrypt takes ~200 ms of CPU: run it off the event loop so live interviews never stall during a login.
    With no hash (unknown email) a dummy hash is checked, so the response time does not reveal the account exists."""
    return await asyncio.to_thread(verify_password, plain, hashed or _DUMMY_HASH) and hashed is not None


async def make_password_hash(password: str) -> str:
    return await asyncio.to_thread(hash_password, password)


def _encode(claims: dict, expires: timedelta) -> str:
    s = get_settings()
    claims = {**claims, "exp": datetime.now(timezone.utc) + expires}
    return jwt.encode(claims, s.jwt_secret_key, algorithm=s.jwt_algorithm)


def create_access_token(user_id: str, org_id: str, token_version: int = 0) -> str:
    return _encode({"sub": user_id, "org": org_id, "type": "access", "tv": token_version},
                   timedelta(minutes=get_settings().access_token_expire_minutes))


def create_refresh_token(user_id: str, org_id: str, token_version: int = 0) -> str:
    return _encode({"sub": user_id, "org": org_id, "type": "refresh", "tv": token_version, "jti": uuid.uuid4().hex},
                   timedelta(days=get_settings().refresh_token_expire_days))


REFRESH_COOKIE = "rs_refresh"


def set_refresh_cookie(response, token: str) -> None:
    """Refresh token in an httpOnly cookie scoped to the auth endpoints: never readable by page scripts."""
    s = get_settings()
    response.set_cookie(REFRESH_COOKIE, token, max_age=s.refresh_token_expire_days * 86400, httponly=True,
                        secure=s.refresh_cookie_secure or s.refresh_cookie_samesite == "none",
                        samesite=s.refresh_cookie_samesite, path="/api/auth")


def clear_refresh_cookie(response) -> None:
    s = get_settings()
    response.delete_cookie(REFRESH_COOKIE, path="/api/auth", httponly=True,
                           secure=s.refresh_cookie_secure or s.refresh_cookie_samesite == "none",
                           samesite=s.refresh_cookie_samesite)


def create_candidate_token(candidate: Candidate) -> str:
    """Scoped to one candidate and one interview; revoked by bumping candidate.session_epoch."""
    return _encode({"sub": str(candidate.id), "iv": str(candidate.interview_id), "ep": candidate.session_epoch or 0,
                    "type": "candidate", "jti": uuid.uuid4().hex},
                   timedelta(hours=get_settings().candidate_token_hours))


def decode_token(token: str) -> dict:
    s = get_settings()
    try:
        return jwt.decode(token, s.jwt_secret_key, algorithms=[s.jwt_algorithm])
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")


def candidate_claims(token: str) -> dict:
    payload = decode_token(token)
    if payload.get("type") != "candidate" or not payload.get("sub") or "iv" not in payload or "ep" not in payload:
        raise HTTPException(401, "Invalid candidate token")
    try:
        payload["sub"] = uuid.UUID(payload["sub"])
        payload["iv"] = uuid.UUID(payload["iv"])
    except (ValueError, TypeError):
        raise HTTPException(401, "Invalid candidate token")
    return payload


def candidate_id_from_token(token: str) -> uuid.UUID:
    return candidate_claims(token)["sub"]


def check_candidate_session(candidate: Candidate, claims: dict) -> None:
    """The token must match this candidate, its interview, and the current session epoch."""
    if (claims["sub"] != candidate.id or claims["iv"] != candidate.interview_id
            or claims["ep"] != (candidate.session_epoch or 0) or candidate.erased_at is not None):
        raise HTTPException(401, "Candidate session is no longer valid")


async def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    payload = decode_token(creds.credentials)
    if payload.get("type") != "access" or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid token type")
    try:
        user_id = uuid.UUID(payload["sub"])
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid token")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    # Revocation: logout-everywhere, deactivation and role changes bump the user's token version.
    if payload.get("tv", 0) != (user.token_version or 0) or str(user.org_id) != str(payload.get("org")):
        raise HTTPException(status_code=401, detail="Session expired")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    from app.models import UserRole
    if user.role != UserRole.ADMIN:
        raise HTTPException(403, "Only organisation admins can do this")
    return user


async def get_current_candidate(
    candidate_id: uuid.UUID,
    creds: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> Candidate:
    claims = candidate_claims(creds.credentials)
    if claims["sub"] != candidate_id:
        raise HTTPException(403, "Token does not belong to this candidate")
    candidate = (await db.execute(select(Candidate).where(Candidate.id == candidate_id))).scalar_one_or_none()
    if not candidate:
        raise HTTPException(404, "Candidate not found")
    check_candidate_session(candidate, claims)
    return candidate


async def get_org_candidate(candidate_id: uuid.UUID, user: User, db: AsyncSession) -> Candidate:
    """Candidate lookup for recruiter routes; 404 for other tenants so existence is not leaked."""
    result = await db.execute(
        select(Candidate)
        .join(Interview, Interview.id == Candidate.interview_id)
        .where(Candidate.id == candidate_id, Interview.org_id == user.org_id)
    )
    candidate = result.scalar_one_or_none()
    if not candidate:
        raise HTTPException(404, "Candidate not found")
    return candidate


async def get_org_interview(interview_id: uuid.UUID, user: User, db: AsyncSession) -> Interview:
    result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    return interview


def audit(db: AsyncSession, user: User | None, action: str, target_type: str, target_id,
          meta: dict | None = None, request: Request | None = None, org_id=None) -> None:
    db.add(AuditLog(
        org_id=org_id or (user.org_id if user else None),
        user_id=user.id if user else None,
        action=action,
        target_type=target_type,
        target_id=target_id,
        meta=meta or {},
        ip_address=request.client.host if request and request.client else None,
    ))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
