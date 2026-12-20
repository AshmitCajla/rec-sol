import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import jwt, JWTError
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import get_settings
from app.database import get_db
from app.models import User, Candidate, Interview, AuditLog

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def _encode(claims: dict, expires: timedelta) -> str:
    s = get_settings()
    claims = {**claims, "exp": datetime.now(timezone.utc) + expires}
    return jwt.encode(claims, s.jwt_secret_key, algorithm=s.jwt_algorithm)


def create_access_token(user_id: str, org_id: str) -> str:
    return _encode({"sub": user_id, "org": org_id, "type": "access"},
                   timedelta(minutes=get_settings().access_token_expire_minutes))


def create_refresh_token(user_id: str, org_id: str) -> str:
    return _encode({"sub": user_id, "org": org_id, "type": "refresh"},
                   timedelta(days=get_settings().refresh_token_expire_days))


def create_candidate_token(candidate_id: uuid.UUID) -> str:
    """Scoped to exactly one candidate; the only credential accepted on candidate routes."""
    return _encode({"sub": str(candidate_id), "type": "candidate"},
                   timedelta(hours=get_settings().candidate_token_hours))


def decode_token(token: str) -> dict:
    s = get_settings()
    try:
        return jwt.decode(token, s.jwt_secret_key, algorithms=[s.jwt_algorithm])
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")


def candidate_id_from_token(token: str) -> uuid.UUID:
    payload = decode_token(token)
    if payload.get("type") != "candidate" or not payload.get("sub"):
        raise HTTPException(401, "Invalid candidate token")
    return uuid.UUID(payload["sub"])


async def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    payload = decode_token(creds.credentials)
    if payload.get("type") != "access" or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid token type")
    result = await db.execute(select(User).where(User.id == uuid.UUID(payload["sub"])))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    return user


async def get_current_candidate(
    candidate_id: uuid.UUID,
    creds: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> Candidate:
    if candidate_id_from_token(creds.credentials) != candidate_id:
        raise HTTPException(403, "Token does not belong to this candidate")
    candidate = (await db.execute(select(Candidate).where(Candidate.id == candidate_id))).scalar_one_or_none()
    if not candidate:
        raise HTTPException(404, "Candidate not found")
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
