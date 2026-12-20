"""Organisation settings, team and access management, and the audit trail. Admin-only where it changes access."""
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, require_admin, hash_token, audit
from app.config import get_settings, MAX_RECORDING_RETENTION_DAYS
from app.database import get_db
from app.models import Organization, User, UserRole, TeamInvitation, AuditLog
from app.services.consent import providers
from app.services.recordings import org_retention_summary

router = APIRouter(prefix="/api/org", tags=["organisation"])
INVITE_DAYS = 7


async def _org(db: AsyncSession, user: User) -> Organization:
    return (await db.execute(select(Organization).where(Organization.id == user.org_id))).scalar_one()


async def _org_out(db: AsyncSession, org: Organization) -> dict:
    s = get_settings()
    return {
        "id": str(org.id), "name": org.name,
        "recording": await org_retention_summary(db, org),
        "retention": {"transcript_days": s.retention_transcript_days, "resume_days": s.retention_resume_days,
                      "proctoring_days": s.retention_proctoring_days},
        "providers": providers(),
        "consent_policy_version": s.consent_policy_version,
    }


@router.get("")
async def get_org(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _org_out(db, await _org(db, user))


class OrgSettings(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    recording_retention_days: int | None = Field(default=None, ge=1, le=MAX_RECORDING_RETENTION_DAYS)


@router.patch("/settings")
async def update_settings(body: OrgSettings, request: Request, user: User = Depends(require_admin),
                          db: AsyncSession = Depends(get_db)):
    org = await _org(db, user)
    changes = {}
    if body.name is not None:
        org.name = body.name.strip()
        changes["name"] = org.name
    if body.recording_retention_days is not None:
        cap = min(get_settings().recording_retention_days, MAX_RECORDING_RETENTION_DAYS)
        if body.recording_retention_days > cap:
            raise HTTPException(422, f"Recording retention cannot exceed {cap} days on this deployment")
        org.settings = {**(org.settings or {}), "recording_retention_days": body.recording_retention_days}
        changes["recording_retention_days"] = body.recording_retention_days
    audit(db, user, "org_settings_updated", "organization", org.id, changes, request)
    await db.flush()
    return await _org_out(db, org)


def _member(u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "name": u.name, "role": u.role.value, "is_active": bool(u.is_active),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "created_at": u.created_at.isoformat() if u.created_at else None}


@router.get("/members")
async def members(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(User).where(User.org_id == user.org_id).order_by(User.created_at))).scalars().all()
    return [_member(u) for u in rows]


class MemberUpdate(BaseModel):
    role: UserRole | None = None
    is_active: bool | None = None


@router.patch("/members/{member_id}")
async def update_member(member_id: uuid.UUID, body: MemberUpdate, request: Request,
                        user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    member = (await db.execute(select(User).where(User.id == member_id, User.org_id == user.org_id))).scalar_one_or_none()
    if member is None:
        raise HTTPException(404, "Member not found")
    demoting = body.role == UserRole.RECRUITER or body.is_active is False
    if demoting and member.role == UserRole.ADMIN:
        admins = (await db.execute(select(func.count()).select_from(User).where(
            User.org_id == user.org_id, User.role == UserRole.ADMIN, User.is_active.is_(True)))).scalar()
        if admins <= 1:
            raise HTTPException(409, "An organisation needs at least one active admin")
    changes = body.model_dump(exclude_unset=True)
    if body.role is not None:
        member.role = body.role
    if body.is_active is not None:
        member.is_active = body.is_active
    # Any change of access revokes the member's existing sessions.
    member.token_version = (member.token_version or 0) + 1
    audit(db, user, "member_access_changed", "user", member.id,
          {k: (v.value if isinstance(v, UserRole) else v) for k, v in changes.items()}, request)
    await db.flush()
    return _member(member)


class InviteCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: UserRole = UserRole.RECRUITER


def _invite_out(i: TeamInvitation) -> dict:
    now = datetime.now(timezone.utc)
    status = ("accepted" if i.accepted_at else "revoked" if i.revoked_at else "expired" if i.expires_at < now
              else "pending")
    return {"id": str(i.id), "email": i.email, "role": i.role.value, "status": status,
            "expires_at": i.expires_at.isoformat(), "created_at": i.created_at.isoformat() if i.created_at else None}


@router.get("/invitations")
async def invitations(user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(TeamInvitation).where(TeamInvitation.org_id == user.org_id)
                             .order_by(TeamInvitation.created_at.desc()).limit(100))).scalars().all()
    return [_invite_out(i) for i in rows]


@router.post("/invitations")
async def invite(body: InviteCreate, request: Request, user: User = Depends(require_admin),
                 db: AsyncSession = Depends(get_db)):
    email = body.email.strip().lower()
    if (await db.execute(select(User).where(User.email == email))).scalar_one_or_none():
        raise HTTPException(409, "A user with this email already exists")
    token = secrets.token_urlsafe(32)
    inv = TeamInvitation(org_id=user.org_id, email=email, role=body.role, token_hash=hash_token(token),
                         invited_by=user.id, expires_at=datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS))
    db.add(inv)
    await db.flush()
    audit(db, user, "team_member_invited", "team_invitation", inv.id, {"role": body.role.value}, request)
    # The link is shown once to the admin (and never stored in plain text).
    return {**_invite_out(inv), "invite_link": f"/join/{token}"}


@router.delete("/invitations/{invitation_id}")
async def revoke_invitation(invitation_id: uuid.UUID, request: Request, user: User = Depends(require_admin),
                            db: AsyncSession = Depends(get_db)):
    inv = (await db.execute(select(TeamInvitation).where(TeamInvitation.id == invitation_id,
                                                         TeamInvitation.org_id == user.org_id))).scalar_one_or_none()
    if inv is None:
        raise HTTPException(404, "Invitation not found")
    inv.revoked_at = inv.revoked_at or datetime.now(timezone.utc)
    audit(db, user, "team_invitation_revoked", "team_invitation", inv.id, None, request)
    return _invite_out(inv)


@router.get("/audit")
async def audit_log(limit: int = 100, offset: int = 0, action: str | None = None,
                    user: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    q = select(AuditLog, User.name).outerjoin(User, User.id == AuditLog.user_id).where(AuditLog.org_id == user.org_id)
    if action:
        q = q.where(AuditLog.action == action[:100])
    rows = (await db.execute(q.order_by(AuditLog.created_at.desc()).limit(min(max(limit, 1), 500))
                             .offset(max(offset, 0)))).all()
    return [{"id": str(a.id), "action": a.action, "target_type": a.target_type,
             "target_id": str(a.target_id) if a.target_id else None, "actor": name or ("system" if not a.user_id else None),
             "meta": a.meta or {}, "at": a.created_at.isoformat() if a.created_at else None} for a, name in rows]
