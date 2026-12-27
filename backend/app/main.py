import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Annotated
from uuid import uuid4
import csv
import hashlib
import hmac
import io
import json
import logging
import re
import secrets

from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, File, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from pwdlib import PasswordHash
from sqlalchemy import Boolean, DateTime, Enum as SqlEnum, ForeignKey, Index, Integer, String, Text, UniqueConstraint, create_engine, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import settings
from .security import (
    JWTValidationError,
    client_ip,
    generate_csrf_token,
    hash_token,
    jwt_decode,
    jwt_encode,
    normalize_doctor_key,
    rate_limiter,
    sanitize_csv_cell,
    validate_origin,
    verify_csrf_token,
)

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
password_hash = PasswordHash.recommended()
_DUMMY_PASSWORD_HASH = password_hash.hash("timing-safe-dummy-password-not-usable-123")
logger = logging.getLogger("vital_carebot")

ACCESS_COOKIE_NAME = "vc_access"
REFRESH_COOKIE_NAME = "vc_refresh"
CSRF_COOKIE_NAME = "vc_csrf"
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_URGENT_TERMS = (
    "chest pain",
    "can't breathe",
    "cannot breathe",
    "can not breathe",
    "difficulty breathing",
    "trouble breathing",
    "shortness of breath",
    "not breathing",
    "severe bleeding",
    "unconscious",
    "suicid",
    "stroke",
    "heart attack",
    "overdose",
    "anaphylaxis",
    "severe allergic reaction",
    "seizure",
)
_ALLOWED_STATUS_TRANSITIONS = {
    "pending": {"confirmed", "completed", "cancelled"},
    "confirmed": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}


class Base(DeclarativeBase):
    pass


class Role(str, Enum):
    patient = "patient"
    staff = "staff"
    admin = "admin"


class AppointmentStatus(str, Enum):
    pending = "pending"
    confirmed = "confirmed"
    cancelled = "cancelled"
    completed = "completed"


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(SqlEnum(Role), default=Role.patient, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    auth_version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        Index(
            "uq_active_doctor_key_slot",
            "doctor_key",
            "starts_at",
            unique=True,
            sqlite_where=text("status != 'cancelled'"),
            postgresql_where=text("status != 'cancelled'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    doctor: Mapped[str] = mapped_column(String(120), default="Clinic team")
    doctor_key: Mapped[str] = mapped_column(String(120), default="clinic team", index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[AppointmentStatus] = mapped_column(SqlEnum(AppointmentStatus), default=AppointmentStatus.pending)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DoctorAvailability(Base):
    __tablename__ = "doctor_availability"
    __table_args__ = (
        UniqueConstraint("doctor_key", "day_of_week", "start_time", "end_time", name="uq_doctor_key_availability_window"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    doctor: Mapped[str] = mapped_column(String(120), index=True)
    doctor_key: Mapped[str] = mapped_column(String(120), default="", index=True)
    day_of_week: Mapped[int] = mapped_column(Integer)
    start_time: Mapped[str] = mapped_column(String(5))
    end_time: Mapped[str] = mapped_column(String(5))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DoctorException(Base):
    __tablename__ = "doctor_exceptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    doctor: Mapped[str] = mapped_column(String(120), default="All providers")
    doctor_key: Mapped[str] = mapped_column(String(120), default="*", index=True)
    exception_date: Mapped[str] = mapped_column(String(10), index=True)
    start_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    end_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    assigned_staff_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    sources: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FAQ(Base):
    __tablename__ = "faqs"
    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(String(500))
    answer: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now())


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    chunk_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WhatsAppContact(Base):
    __tablename__ = "whatsapp_contacts"
    wa_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WhatsAppWebhookEvent(Base):
    __tablename__ = "whatsapp_webhook_events"
    message_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    wa_id: Mapped[str] = mapped_column(String(40), index=True)
    direction: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(24), default="received")
    last_error: Mapped[str | None] = mapped_column(String(160), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class OneTimeToken(Base):
    __tablename__ = "one_time_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    actor_role: Mapped[str] = mapped_column(String(24), default="system")
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    detail: Mapped[str] = mapped_column(String(255), default="")

def bootstrap_admin_from_environment() -> None:
    if not settings.is_production:
        return

    email = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
    name = os.getenv("BOOTSTRAP_ADMIN_NAME", "").strip()
    password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")

    if not any((email, name, password)):
        return

    if not email or not name or len(name) < 2 or len(password) < 10:
        raise RuntimeError("Admin bootstrap settings are incomplete or invalid.")

    with SessionLocal() as db:
        existing_admin = db.scalar(
            select(User.id).where(User.role == Role.admin).limit(1)
        )
        if existing_admin:
            logger.info("Admin account already exists; bootstrap skipped.")
            return

        existing_user = db.scalar(select(User).where(User.email == email))
        if existing_user:
            raise RuntimeError(
                "Bootstrap email already belongs to another account."
            )

        admin = User(
            name=name,
            email=email,
            password_hash=password_hash.hash(password),
            role=Role.admin,
            active=True,
            email_verified=True,
        )
        db.add(admin)

        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise RuntimeError("Admin bootstrap could not be completed.") from exc

        db.refresh(admin)
        record_audit(
            db,
            "admin.bootstrap_created",
            actor=admin,
            target_type="user",
            target_id=admin.id,
            detail="Initial admin created through deployment configuration",
            commit=True,
        )

        logger.info("Initial admin account created successfully.")
@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.auto_create_tables:
        Base.metadata.create_all(engine)

    bootstrap_admin_from_environment()

    yields

app = FastAPI(title="Vital CareBot API", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Auth-Client", "X-Hub-Signature-256"],
    expose_headers=["X-Total-Count"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if not request.url.path.startswith("/docs") and not request.url.path.startswith("/redoc"):
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    if settings.is_production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path.startswith("/api/") and request.url.path not in ("/api/health", "/api/faqs"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def db_session():
    with SessionLocal() as db:
        yield db


DB = Annotated[Session, Depends(db_session)]


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshTokenIn(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=30, max_length=256)


class ProfileUpdateIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: EmailStr
    role: Role
    email_verified: bool
    active: bool = True


class UserStatusIn(BaseModel):
    active: bool


class AppointmentIn(BaseModel):
    doctor: str = Field(default="Clinic team", min_length=2, max_length=120)
    starts_at: datetime
    reason: str = Field(default="", max_length=300)


class AppointmentRescheduleIn(BaseModel):
    starts_at: datetime
    doctor: str | None = Field(default=None, min_length=2, max_length=120)


class AppointmentStatusIn(BaseModel):
    status: AppointmentStatus


class DoctorAvailabilityIn(BaseModel):
    doctor: str = Field(min_length=2, max_length=120)
    day_of_week: int = Field(ge=0, le=6)
    start_time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end_time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class DoctorExceptionIn(BaseModel):
    doctor: str = Field(default="All providers", min_length=1, max_length=120)
    all_providers: bool = False
    exception_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    start_time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end_time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    reason: str = Field(default="", max_length=200)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = None


class FAQIn(BaseModel):
    question: str = Field(min_length=5, max_length=500)
    answer: str = Field(min_length=5, max_length=5000)
    active: bool = True


class FAQUpdateIn(BaseModel):
    question: str | None = Field(default=None, min_length=5, max_length=500)
    answer: str | None = Field(default=None, min_length=5, max_length=5000)
    active: bool | None = None


class StaffIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)


class WhatsAppContactIn(BaseModel):
    wa_id: str = Field(pattern=r"^[A-Za-z0-9_-]{3,40}$")
    patient_id: int = Field(gt=0)


class TokenIn(BaseModel):
    token: str = Field(min_length=30, max_length=200)


class PasswordResetRequestIn(BaseModel):
    email: EmailStr


class PasswordResetConfirmIn(TokenIn):
    password: str = Field(min_length=10, max_length=128)


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_sources(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except ValueError:
        pass
    return []


def record_audit(
    db: Session,
    action: str,
    actor: User | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    detail: str = "",
    commit: bool = False,
) -> None:
    """Persist a non-sensitive audit entry (never store passwords, tokens, or message bodies)."""
    db.add(
        AuditLog(
            actor_id=actor.id if actor else None,
            actor_role=actor.role.value if actor else "system",
            action=action[:80],
            target_type=target_type[:40] if target_type else None,
            target_id=str(target_id)[:80] if target_id is not None else None,
            detail=detail[:255],
        )
    )
    if commit:
        db.commit()


def enforce_rate_limit(request: Request, scope: str, limit: int, subject: str = "") -> None:
    if not settings.rate_limit_enabled:
        return
    ip = client_ip(request, settings.trusted_proxies)
    key = f"{scope}:{ip}:{subject}" if subject else f"{scope}:{ip}"
    rate_limiter.check(
        key,
        limit=limit,
        window_seconds=60,
        redis_url=settings.redis_url,
        max_keys=settings.rate_limit_max_keys,
    )


def token_for(user: User) -> str:
    now = datetime.now(timezone.utc)
    return jwt_encode(
        {
            "sub": str(user.id),
            "role": user.role.value,
            "ver": user.auth_version,
            "iat": now,
            "exp": now + timedelta(minutes=settings.access_token_minutes),
        },
        settings.secret_key,
    )


def issue_refresh_token(user: User, db: Session) -> str:
    raw_token = secrets.token_urlsafe(48)
    expires = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days)
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token(raw_token), expires_at=expires))
    return raw_token


def revoke_user_sessions(user: User, db: Session) -> None:
    now = datetime.now(timezone.utc)
    user.auth_version += 1
    for item in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        item.revoked_at = now


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        samesite="none",
        secure=settings.is_production,
        max_age=settings.access_token_minutes * 60,
        path="/api",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        samesite="none",
        secure=settings.is_production,
        max_age=settings.refresh_token_days * 86400,
        path="/api/auth",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=generate_csrf_token(),
        httponly=False,
        samesite="none",
        secure=settings.is_production,
        max_age=settings.refresh_token_days * 86400,
        path="/",
    )
def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/api", samesite="none", secure=settings.is_production)
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/auth", samesite="none", secure=settings.is_production)
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/", samesite="none", secure=settings.is_production)


def smtp_configured() -> bool:
    from .email import configured
    return configured()


def issue_one_time_email(user: User, kind: str, db: Session) -> bool:
    from urllib.parse import quote
    from .email import send_security_email

    raw_token = secrets.token_urlsafe(36)
    now = datetime.now(timezone.utc)
    for old_token in db.scalars(
        select(OneTimeToken).where(OneTimeToken.user_id == user.id, OneTimeToken.kind == kind, OneTimeToken.used_at.is_(None))
    ).all():
        old_token.used_at = now
    expires = now + timedelta(minutes=45 if kind == "email_verify" else 30)
    db.add(OneTimeToken(user_id=user.id, kind=kind, token_hash=hash_token(raw_token), expires_at=expires))
    db.commit()
    action = "verify your email" if kind == "email_verify" else "reset your password"
    parameter = "verify_token" if kind == "email_verify" else "reset_token"
    link = f"{settings.frontend_url.rstrip('/')}/?{parameter}={quote(raw_token)}"
    try:
        send_security_email(
            user.email,
            f"Vital CareBot {action}",
            f"Use this link to {action}:\n\n{link}\n\nThis link expires in 45 minutes."
            if kind == "email_verify"
            else f"Use this link to {action}:\n\n{link}\n\nThis link expires in 30 minutes. If you did not request it, you can ignore this message.",
        )
        return True
    except Exception:
        logger.exception("Security email delivery failed")
        return False


def consume_one_time_token(raw_token: str, kind: str, db: Session) -> User:
    digest = hash_token(raw_token)
    token = db.scalar(select(OneTimeToken).where(OneTimeToken.token_hash == digest, OneTimeToken.kind == kind))
    now = datetime.now(timezone.utc)
    if not token or token.used_at is not None:
        record_audit(db, f"auth.{kind}_failed", target_type="one_time_token", detail="Invalid or already-used token", commit=True)
        raise HTTPException(status_code=400, detail="This link is invalid or has already been used")
    expiry = _as_utc(token.expires_at)
    if expiry <= now:
        token.used_at = now
        db.commit()
        record_audit(db, f"auth.{kind}_failed", target_type="user", target_id=token.user_id, detail="Expired token", commit=True)
        raise HTTPException(status_code=400, detail="This link has expired")
    # Atomic conditional update prevents concurrent double-consumption (TOCTOU).
    res = db.execute(
        update(OneTimeToken)
        .where(OneTimeToken.id == token.id, OneTimeToken.used_at.is_(None))
        .values(used_at=now)
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=400, detail="This link is invalid or has already been used")
    user = db.get(User, token.user_id)
    if not user:
        db.rollback()
        raise HTTPException(status_code=400, detail="This link is invalid")
    return user


def _enforce_cookie_csrf(
    request: Request,
    vc_csrf: str | None,
    x_csrf_token: str | None,
) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if not validate_origin(request, settings.allowed_origins, require_header=settings.is_production):
        raise HTTPException(status_code=403, detail="Invalid request origin")
    if not verify_csrf_token(vc_csrf, x_csrf_token):
        raise HTTPException(status_code=403, detail="CSRF verification failed")


def _decode_user_from_token(raw_jwt: str, db: Session) -> User | None:
    try:
        payload = jwt_decode(raw_jwt, settings.secret_key)
        user = db.get(User, int(payload["sub"]))
        if user and int(payload.get("ver", 0)) != user.auth_version:
            return None
        if not user or not user.active:
            return None
        return user
    except (JWTValidationError, KeyError, ValueError):
        return None


def current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    vc_access: str | None = Cookie(default=None),
    vc_csrf: str | None = Cookie(default=None),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    db: Session = Depends(db_session),
) -> User:
    using_bearer = bool(authorization and authorization.startswith("Bearer "))
    raw_jwt: str | None = None
    if using_bearer and authorization:
        raw_jwt = authorization[7:]
    elif vc_access:
        raw_jwt = vc_access
        _enforce_cookie_csrf(request, vc_csrf, x_csrf_token)
    if not raw_jwt:
        raise HTTPException(status_code=401, detail="Sign in required")
    user = _decode_user_from_token(raw_jwt, db)
    if not user:
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    return user


Current = Annotated[User, Depends(current_user)]


def allow(*roles: Role):
    def check(user: Current) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="You do not have permission to do that")
        return user
    return check


@app.get("/")
def root():
    return {
        "service": "Vital CareBot API",
        "status": "ok",
        "docs": "/docs",
        "health": "/api/health",
    }


@app.get("/api/health")
def health(db: DB):
    db.execute(select(1))
    return {
        "status": "ok",
        "database": "connected",
        "dialect": engine.dialect.name,
        "ai_configured": bool(settings.llm_api_key and settings.llm_model),
        "clinic_timezone": settings.clinic_timezone,
    }


@app.post("/api/auth/register", status_code=201)
def register(data: RegisterIn, request: Request, db: DB):
    enforce_rate_limit(request, "register", settings.rate_limit_auth_per_minute)
    email = data.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user = User(name=data.name.strip(), email=email, password_hash=password_hash.hash(data.password), role=Role.patient)
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists") from exc
    db.refresh(user)
    record_audit(db, "auth.register", actor=user, target_type="user", target_id=user.id, detail="Patient account registered", commit=True)
    sent = issue_one_time_email(user, "email_verify", db) if smtp_configured() else False
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role.value,
        "email_verified": user.email_verified,
        "verification_required": smtp_configured(),
        "verification_sent": sent,
    }


@app.post("/api/auth/login")
def login(
    data: LoginIn,
    request: Request,
    response: Response,
    db: DB,
    x_auth_client: str | None = Header(default=None, alias="X-Auth-Client"),
):
    email = data.email.lower()
    enforce_rate_limit(request, "login", settings.rate_limit_auth_per_minute, subject=email)
    user = db.scalar(select(User).where(User.email == email))
    if not user:
        # Constant-time dummy verification reduces account-enumeration timing leak.
        password_hash.verify(data.password, _DUMMY_PASSWORD_HASH)
        record_audit(db, "auth.login_failed", target_type="user", detail="Invalid credentials", commit=True)
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    if not password_hash.verify(data.password, user.password_hash):
        record_audit(db, "auth.login_failed", target_type="user", target_id=user.id, detail="Invalid credentials", commit=True)
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    if not user.active:
        record_audit(db, "auth.login_blocked_inactive", actor=user, target_type="user", target_id=user.id, detail="Inactive account attempted login", commit=True)
        raise HTTPException(status_code=403, detail="This account is inactive. Contact the clinic administrator.")
    if smtp_configured() and not user.email_verified:
        record_audit(db, "auth.login_blocked_unverified", actor=user, target_type="user", target_id=user.id, detail="Unverified email attempted login", commit=True)
        raise HTTPException(status_code=403, detail="Verify your email before signing in")
    access = token_for(user)
    refresh_raw = issue_refresh_token(user, db)
    record_audit(db, "auth.login_success", actor=user, target_type="user", target_id=user.id, detail="Issued session cookies", commit=True)
    set_auth_cookies(response, access, refresh_raw)
    body: dict = {
        "access_token": access,
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
        "user": UserOut.model_validate(user),
    }
    # Never expose refresh_token in JSON for browser sessions; opt-in only for non-browser API clients.
    if (x_auth_client or "").lower() == "api":
        body["refresh_token"] = refresh_raw
    return body


@app.post("/api/auth/refresh")
def refresh_session(
    request: Request,
    response: Response,
    db: DB,
    data: RefreshTokenIn | None = None,
    vc_refresh: str | None = Cookie(default=None),
    x_auth_client: str | None = Header(default=None, alias="X-Auth-Client"),
):
    enforce_rate_limit(request, "refresh", settings.rate_limit_auth_per_minute)
    body_token = data.refresh_token if data and data.refresh_token else None
    raw_token = body_token or vc_refresh
    if not raw_token:
        raise HTTPException(status_code=401, detail="Refresh token is required")
    if not body_token and not validate_origin(request, settings.allowed_origins, require_header=settings.is_production):
        raise HTTPException(status_code=403, detail="Invalid request origin")
    record = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token)))
    now = datetime.now(timezone.utc)
    if not record:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token is invalid")
    user = db.get(User, record.user_id)
    if record.revoked_at is not None:
        if user:
            revoke_user_sessions(user, db)
            record_audit(db, "auth.token_reuse_detected", actor=user, target_type="user", target_id=user.id, detail="Revoked all sessions after refresh token reuse")
        db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token has been revoked")
    if _as_utc(record.expires_at) <= now:
        record.revoked_at = now
        db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token has expired")
    if not user or not user.active:
        record.revoked_at = now
        db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    # Atomic rotation prevents concurrent dual-rotation race conditions.
    rotated = db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == record.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if rotated.rowcount != 1:
        db.rollback()
        user = db.get(User, record.user_id)
        if user:
            revoke_user_sessions(user, db)
            record_audit(db, "auth.token_reuse_detected", actor=user, target_type="user", target_id=user.id, detail="Revoked all sessions after concurrent refresh reuse")
            db.commit()
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token has been revoked")
    new_access = token_for(user)
    new_refresh = issue_refresh_token(user, db)
    record_audit(db, "auth.token_refresh", actor=user, target_type="user", target_id=user.id, detail="Rotated refresh token", commit=True)
    set_auth_cookies(response, new_access, new_refresh)
    body: dict = {
        "access_token": new_access,
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
        "user": UserOut.model_validate(user),
    }
    if (x_auth_client or "").lower() == "api":
        body["refresh_token"] = new_refresh
    return body


@app.post("/api/auth/verify-email", status_code=200)
def verify_email(data: TokenIn, request: Request, db: DB):
    enforce_rate_limit(request, "verify_email", settings.rate_limit_reset_per_minute)
    user = consume_one_time_token(data.token, "email_verify", db)
    user.email_verified = True
    record_audit(db, "auth.email_verified", actor=user, target_type="user", target_id=user.id, detail="Email address verified", commit=True)
    return {"verified": True}


@app.post("/api/auth/verification/request", status_code=202)
def resend_verification(data: PasswordResetRequestIn, request: Request, db: DB):
    enforce_rate_limit(request, "verify_request", settings.rate_limit_reset_per_minute, subject=data.email.lower())
    user = db.scalar(select(User).where(User.email == data.email.lower(), User.active.is_(True))) if smtp_configured() else None
    if user and not user.email_verified:
        issue_one_time_email(user, "email_verify", db)
    return {"accepted": True}


@app.post("/api/auth/password-reset/request", status_code=202)
def request_password_reset(data: PasswordResetRequestIn, request: Request, db: DB):
    enforce_rate_limit(request, "password_reset_request", settings.rate_limit_reset_per_minute, subject=data.email.lower())
    if smtp_configured():
        user = db.scalar(select(User).where(User.email == data.email.lower(), User.active.is_(True)))
        if user:
            issue_one_time_email(user, "password_reset", db)
    return {"accepted": True, "message": "If the account exists and email is configured, recovery instructions will be sent."}


@app.post("/api/auth/password-reset/confirm", status_code=200)
def confirm_password_reset(data: PasswordResetConfirmIn, request: Request, response: Response, db: DB):
    enforce_rate_limit(request, "password_reset_confirm", settings.rate_limit_reset_per_minute)
    user = consume_one_time_token(data.token, "password_reset", db)
    user.password_hash = password_hash.hash(data.password)
    revoke_user_sessions(user, db)
    record_audit(db, "auth.password_reset", actor=user, target_type="user", target_id=user.id, detail="Password reset and prior sessions revoked", commit=True)
    clear_auth_cookies(response)
    return {"reset": True}


@app.post("/api/auth/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    db: DB,
    data: RefreshTokenIn | None = None,
    authorization: str | None = Header(default=None),
    vc_access: str | None = Cookie(default=None),
    vc_refresh: str | None = Cookie(default=None),
):
    """Safely log out and revoke refresh cookie even if the access token has already expired."""
    body_token = data.refresh_token if data and data.refresh_token else None
    if not body_token and (vc_refresh or vc_access):
        if not validate_origin(request, settings.allowed_origins, require_header=settings.is_production):
            raise HTTPException(status_code=403, detail="Invalid request origin")
    actor: User | None = None
    if authorization and authorization.startswith("Bearer "):
        actor = _decode_user_from_token(authorization[7:], db)
    elif vc_access:
        actor = _decode_user_from_token(vc_access, db)
    raw_token = body_token or vc_refresh
    if raw_token:
        record = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token)))
        if record and record.revoked_at is None:
            record.revoked_at = datetime.now(timezone.utc)
            if actor is None:
                actor = db.get(User, record.user_id)
    if actor:
        record_audit(db, "auth.logout", actor=actor, target_type="user", target_id=actor.id, detail="User signed out", commit=True)
    elif raw_token:
        db.commit()
    clear_auth_cookies(response)
    return Response(status_code=204)


@app.get("/api/auth/me", response_model=UserOut)
def me(user: Current):
    return user


@app.patch("/api/auth/me", response_model=UserOut)
def update_me(data: ProfileUpdateIn, user: Current, db: DB):
    user.name = data.name.strip()
    record_audit(db, "user.profile_updated", actor=user, target_type="user", target_id=user.id, detail="Updated display name", commit=True)
    db.refresh(user)
    return user


@app.post("/api/auth/change-password")
def change_password(data: ChangePasswordIn, request: Request, response: Response, user: Current, db: DB):
    enforce_rate_limit(request, "change_password", settings.rate_limit_reset_per_minute, subject=str(user.id))
    if not password_hash.verify(data.current_password, user.password_hash):
        record_audit(db, "auth.password_change_failed", actor=user, target_type="user", target_id=user.id, detail="Incorrect current password", commit=True)
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if data.current_password == data.new_password:
        raise HTTPException(status_code=422, detail="Choose a different password from your current one")
    user.password_hash = password_hash.hash(data.new_password)
    revoke_user_sessions(user, db)
    new_access = token_for(user)
    new_refresh = issue_refresh_token(user, db)
    record_audit(db, "auth.password_changed", actor=user, target_type="user", target_id=user.id, detail="Changed password and rotated sessions", commit=True)
    set_auth_cookies(response, new_access, new_refresh)
    return {"changed": True, "access_token": new_access, "token_type": "bearer", "expires_in": settings.access_token_minutes * 60}


def _check_doctor_availability(db: Session, doctor_key: str, starts_utc: datetime) -> None:
    """Enforce configured UTC availability windows and date exceptions/holidays."""
    date_str = starts_utc.strftime("%Y-%m-%d")
    hhmm = starts_utc.strftime("%H:%M")

    exceptions = db.scalars(
        select(DoctorException).where(
            DoctorException.exception_date == date_str,
            or_(DoctorException.doctor_key == "*", DoctorException.doctor_key == doctor_key),
        )
    ).all()
    for exc in exceptions:
        if not exc.start_time or not exc.end_time:
            raise HTTPException(
                status_code=422,
                detail=f"Provider is unavailable on {date_str} (UTC){': ' + exc.reason if exc.reason else ''}",
            )
        if exc.start_time <= hhmm < exc.end_time:
            raise HTTPException(
                status_code=422,
                detail=f"Selected time falls inside an unavailable break ({exc.start_time}-{exc.end_time} UTC)",
            )

    rules = db.scalars(
        select(DoctorAvailability).where(DoctorAvailability.doctor_key == doctor_key, DoctorAvailability.active.is_(True))
    ).all()
    if not rules:
        return
    weekday = starts_utc.weekday()
    if not any(rule.day_of_week == weekday and rule.start_time <= hhmm < rule.end_time for rule in rules):
        raise HTTPException(status_code=422, detail="Selected time is outside the provider's available hours (UTC)")


@app.get("/api/doctors/availability")
def list_availability(_: Current, db: DB, doctor: str | None = Query(default=None, max_length=120)):
    query = select(DoctorAvailability).where(DoctorAvailability.active.is_(True)).order_by(
        DoctorAvailability.doctor_key, DoctorAvailability.day_of_week, DoctorAvailability.start_time
    )
    if doctor:
        query = query.where(DoctorAvailability.doctor_key == normalize_doctor_key(doctor))
    rows = db.scalars(query).all()
    return [
        {
            "id": r.id,
            "doctor": r.doctor,
            "doctor_key": r.doctor_key,
            "day_of_week": r.day_of_week,
            "start_time": r.start_time,
            "end_time": r.end_time,
            "active": r.active,
        }
        for r in rows
    ]


@app.post("/api/admin/availability", status_code=201)
def create_availability(data: DoctorAvailabilityIn, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    if not _HHMM_RE.match(data.start_time) or not _HHMM_RE.match(data.end_time) or data.start_time >= data.end_time:
        raise HTTPException(status_code=422, detail="Start time must be earlier than end time (HH:MM UTC)")
    doctor = data.doctor.strip()
    doctor_key = normalize_doctor_key(doctor)
    rule = DoctorAvailability(
        doctor=doctor,
        doctor_key=doctor_key,
        day_of_week=data.day_of_week,
        start_time=data.start_time,
        end_time=data.end_time,
    )
    db.add(rule)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="That availability window already exists") from exc
    db.refresh(rule)
    record_audit(db, "availability.created", actor=user, target_type="availability", target_id=rule.id, detail=f"{doctor} day={rule.day_of_week} {rule.start_time}-{rule.end_time} UTC", commit=True)
    return {
        "id": rule.id,
        "doctor": rule.doctor,
        "doctor_key": rule.doctor_key,
        "day_of_week": rule.day_of_week,
        "start_time": rule.start_time,
        "end_time": rule.end_time,
        "active": rule.active,
    }


@app.delete("/api/admin/availability/{availability_id}", status_code=204)
def delete_availability(availability_id: int, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    rule = db.get(DoctorAvailability, availability_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Availability window not found")
    detail = f"{rule.doctor} day={rule.day_of_week} {rule.start_time}-{rule.end_time} UTC"
    db.delete(rule)
    record_audit(db, "availability.deleted", actor=user, target_type="availability", target_id=availability_id, detail=detail, commit=True)
    return Response(status_code=204)


@app.get("/api/doctors/exceptions")
def list_exceptions(_: Current, db: DB, doctor: str | None = Query(default=None, max_length=120)):
    query = select(DoctorException).order_by(DoctorException.exception_date, DoctorException.doctor_key)
    if doctor:
        dkey = normalize_doctor_key(doctor)
        query = query.where(or_(DoctorException.doctor_key == "*", DoctorException.doctor_key == dkey))
    rows = db.scalars(query.limit(200)).all()
    return [
        {
            "id": e.id,
            "doctor": e.doctor,
            "doctor_key": e.doctor_key,
            "exception_date": e.exception_date,
            "start_time": e.start_time,
            "end_time": e.end_time,
            "reason": e.reason,
        }
        for e in rows
    ]


@app.post("/api/admin/availability/exceptions", status_code=201)
def create_exception(data: DoctorExceptionIn, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    if not _DATE_RE.match(data.exception_date):
        raise HTTPException(status_code=422, detail="Exception date must use YYYY-MM-DD format")
    try:
        datetime.strptime(data.exception_date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid calendar date") from exc
    if bool(data.start_time) != bool(data.end_time):
        raise HTTPException(status_code=422, detail="Provide both start and end time for a break, or leave both empty for a full-day closure")
    if data.start_time and data.end_time and data.start_time >= data.end_time:
        raise HTTPException(status_code=422, detail="Break start time must be earlier than end time (HH:MM UTC)")
    doctor = "All providers" if data.all_providers else data.doctor.strip()
    doctor_key = "*" if data.all_providers else normalize_doctor_key(doctor)
    item = DoctorException(
        doctor=doctor,
        doctor_key=doctor_key,
        exception_date=data.exception_date,
        start_time=data.start_time,
        end_time=data.end_time,
        reason=data.reason.strip(),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    window = f"{item.start_time}-{item.end_time}" if item.start_time else "all-day"
    record_audit(db, "availability.exception_created", actor=user, target_type="doctor_exception", target_id=item.id, detail=f"{doctor} {item.exception_date} {window}", commit=True)
    return {
        "id": item.id,
        "doctor": item.doctor,
        "doctor_key": item.doctor_key,
        "exception_date": item.exception_date,
        "start_time": item.start_time,
        "end_time": item.end_time,
        "reason": item.reason,
    }


@app.delete("/api/admin/availability/exceptions/{exception_id}", status_code=204)
def delete_exception(exception_id: int, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    item = db.get(DoctorException, exception_id)
    if not item:
        raise HTTPException(status_code=404, detail="Availability exception not found")
    detail = f"{item.doctor} {item.exception_date}"
    db.delete(item)
    record_audit(db, "availability.exception_deleted", actor=user, target_type="doctor_exception", target_id=exception_id, detail=detail, commit=True)
    return Response(status_code=204)


@app.get("/api/appointments")
def appointments(
    user: Current,
    response: Response,
    db: DB,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: AppointmentStatus | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
):
    base_query = select(Appointment)
    if user.role == Role.patient:
        base_query = base_query.where(Appointment.patient_id == user.id)
    if status:
        base_query = base_query.where(Appointment.status == status)
    if search and search.strip():
        needle = f"%{search.strip().lower()}%"
        base_query = base_query.where(or_(func.lower(Appointment.doctor).like(needle), func.lower(Appointment.reason).like(needle)))
    total = db.scalar(select(func.count()).select_from(base_query.subquery())) or 0
    rows = db.scalars(base_query.order_by(Appointment.starts_at).offset(offset).limit(limit)).all()
    response.headers["X-Total-Count"] = str(total)
    return [
        {
            "id": x.id,
            "doctor": x.doctor,
            "starts_at": _as_utc(x.starts_at),
            "status": x.status.value,
            "reason": x.reason,
        }
        for x in rows
    ]


@app.post("/api/appointments", status_code=201)
def book_appointment(data: AppointmentIn, user: Current, db: DB):
    if user.role != Role.patient:
        raise HTTPException(status_code=403, detail="Only patients can book appointments")
    starts = data.starts_at
    if starts.tzinfo is None:
        raise HTTPException(status_code=422, detail="Appointment time must include a timezone")
    starts_utc = starts.astimezone(timezone.utc)
    if starts_utc <= datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="Choose a future appointment time")
    doctor = data.doctor.strip()
    doctor_key = normalize_doctor_key(doctor)
    _check_doctor_availability(db, doctor_key, starts_utc)
    existing = db.scalar(
        select(Appointment).where(
            Appointment.doctor_key == doctor_key,
            Appointment.starts_at == starts_utc,
            Appointment.status != AppointmentStatus.cancelled,
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="That doctor and time are already booked")
    booking = Appointment(patient_id=user.id, doctor=doctor, doctor_key=doctor_key, starts_at=starts_utc, reason=data.reason.strip())
    db.add(booking)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="That doctor and time are already booked") from exc
    db.refresh(booking)
    record_audit(db, "appointment.created", actor=user, target_type="appointment", target_id=booking.id, detail=f"doctor_key={doctor_key}", commit=True)
    return {"id": booking.id, "doctor": booking.doctor, "starts_at": _as_utc(booking.starts_at), "status": booking.status.value, "reason": booking.reason}


@app.patch("/api/appointments/{appointment_id}/reschedule")
def reschedule_appointment(appointment_id: int, data: AppointmentRescheduleIn, user: Current, db: DB):
    item = db.get(Appointment, appointment_id)
    if not item or (user.role == Role.patient and item.patient_id != user.id):
        raise HTTPException(status_code=404, detail="Appointment not found")
    if item.status in (AppointmentStatus.completed, AppointmentStatus.cancelled):
        raise HTTPException(status_code=409, detail="This appointment cannot be rescheduled")
    if data.starts_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="Appointment time must include a timezone")
    starts_utc = data.starts_at.astimezone(timezone.utc)
    if starts_utc <= datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="Choose a future appointment time")
    doctor = data.doctor.strip() if data.doctor else item.doctor
    doctor_key = normalize_doctor_key(doctor)
    _check_doctor_availability(db, doctor_key, starts_utc)
    conflict = db.scalar(
        select(Appointment).where(
            Appointment.id != item.id,
            Appointment.doctor_key == doctor_key,
            Appointment.starts_at == starts_utc,
            Appointment.status != AppointmentStatus.cancelled,
        )
    )
    if conflict:
        raise HTTPException(status_code=409, detail="That doctor and time are already booked")
    item.doctor = doctor
    item.doctor_key = doctor_key
    item.starts_at = starts_utc
    if user.role == Role.patient and item.status == AppointmentStatus.confirmed:
        item.status = AppointmentStatus.pending
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="That doctor and time are already booked") from exc
    record_audit(db, "appointment.rescheduled", actor=user, target_type="appointment", target_id=item.id, detail=f"doctor_key={doctor_key} starts_at={starts_utc.isoformat()}", commit=True)
    return {"id": item.id, "doctor": item.doctor, "starts_at": _as_utc(item.starts_at), "status": item.status.value, "reason": item.reason}


@app.patch("/api/appointments/{appointment_id}/cancel")
def cancel_appointment(appointment_id: int, user: Current, db: DB):
    item = db.get(Appointment, appointment_id)
    if not item or (user.role == Role.patient and item.patient_id != user.id):
        raise HTTPException(status_code=404, detail="Appointment not found")
    if item.status in (AppointmentStatus.completed, AppointmentStatus.cancelled):
        raise HTTPException(status_code=409, detail="This appointment cannot be cancelled")
    item.status = AppointmentStatus.cancelled
    record_audit(db, "appointment.cancelled", actor=user, target_type="appointment", target_id=item.id, detail="Appointment cancelled", commit=True)
    return {"status": item.status.value}


@app.patch("/api/admin/appointments/{appointment_id}/status")
def update_appointment_status(appointment_id: int, data: AppointmentStatusIn, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    item = db.get(Appointment, appointment_id)
    if not item:
        raise HTTPException(status_code=404, detail="Appointment not found")
    previous = item.status.value
    target_status = data.status.value
    if target_status == previous:
        return {"id": item.id, "status": previous}
    allowed = _ALLOWED_STATUS_TRANSITIONS.get(previous, set())
    if target_status not in allowed:
        raise HTTPException(status_code=409, detail=f"Cannot transition appointment from '{previous}' to '{target_status}'")
    item.status = data.status
    record_audit(db, "appointment.status_changed", actor=user, target_type="appointment", target_id=item.id, detail=f"{previous} -> {target_status}", commit=True)
    return {"id": item.id, "status": item.status.value}


def safe_faq_answer(question: str, db: Session) -> str | None:
    strip_chars = ".,?!:;()\"'[]{}"
    terms = {w.lower().strip(strip_chars) for w in question.split() if len(w.strip(strip_chars)) >= 3}
    best_answer: str | None = None
    best_score = 0.0
    for faq in db.scalars(select(FAQ).where(FAQ.active.is_(True))).all():
        words = {w.lower().strip(strip_chars) for w in faq.question.split() if len(w.strip(strip_chars)) >= 3}
        if not words:
            continue
        score = len(terms & words) / len(words)
        if score >= 0.45 and score > best_score:
            best_score = score
            best_answer = faq.answer
    return best_answer


@app.post("/api/chat")
def chat(data: MessageIn, request: Request, user: Current, db: DB):
    enforce_rate_limit(request, "chat", settings.rate_limit_chat_per_minute, subject=str(user.id))
    return _process_chat_message(data, user, db)


def _process_chat_message(data: MessageIn, user: User, db: Session) -> dict:
    if data.conversation_id:
        conv = db.get(Conversation, data.conversation_id)
        if not conv or conv.patient_id != user.id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if conv.status in ("handoff", "resolved"):
            raise HTTPException(status_code=409, detail="This conversation is with clinic staff")
        if conv.status == "active":
            db.add(Message(conversation_id=conv.id, sender_id=user.id, body=data.text))
            db.commit()
            return {"conversation_id": conv.id, "reply": None, "handoff": False, "status": conv.status, "sources": [], "bot_replied": False}
    else:
        conv = Conversation(patient_id=user.id)
        db.add(conv)
        db.flush()
    db.add(Message(conversation_id=conv.id, sender_id=user.id, body=data.text))
    lower = data.text.lower()
    urgent = any(term in lower for term in _URGENT_TERMS)
    wants_human = any(term in lower for term in ("human", "staff", "person", "agent"))
    answer: str | None = None
    sources: list[str] = []
    if urgent:
        conv.status = "handoff"
        handoff = True
        reply = "This may need urgent professional attention. Please contact your local emergency service or go to the nearest emergency department now. I have also flagged this conversation for clinic staff."
        record_audit(db, "chat.urgent_handoff", actor=user, target_type="conversation", target_id=conv.id, detail="Escalated due to urgent term")
    elif wants_human:
        conv.status = "handoff"
        handoff = True
        reply = "I’ve sent this conversation to the clinic team for follow-up. If you need immediate care, contact local emergency services."
        record_audit(db, "chat.human_handoff", actor=user, target_type="conversation", target_id=conv.id, detail="Patient requested human staff")
    else:
        faq_answer = safe_faq_answer(data.text, db)
        if faq_answer is not None:
            answer = faq_answer
            sources = ["Approved clinic FAQ"]
        else:
            try:
                from .rag import answer as rag_answer
                grounded = rag_answer(data.text)
                if grounded:
                    answer = grounded["text"]
                    sources = grounded["sources"]
            except Exception:
                logger.exception("RAG response failed")
        handoff = answer is None
        if handoff:
            conv.status = "handoff"
            reply = "I don’t have an approved answer for that. I’ve sent this conversation to the clinic team for follow-up. If you need immediate care, contact local emergency services."
            record_audit(db, "chat.fallback_handoff", actor=user, target_type="conversation", target_id=conv.id, detail="No approved FAQ/RAG answer")
        else:
            reply = answer
    final_sources = sources if answer and not handoff else []
    db.add(Message(conversation_id=conv.id, sender_id=None, body=reply, sources=json.dumps(final_sources) if final_sources else None))
    db.commit()
    return {"conversation_id": conv.id, "reply": reply, "handoff": handoff, "status": conv.status, "sources": final_sources, "bot_replied": True}


@app.get("/api/conversations")
def conversations(
    user: Current,
    response: Response,
    db: DB,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: str | None = Query(default=None, max_length=24),
):
    base_query = select(Conversation)
    if user.role == Role.patient:
        base_query = base_query.where(Conversation.patient_id == user.id)
    elif user.role == Role.staff:
        base_query = base_query.where((Conversation.status == "handoff") | (Conversation.assigned_staff_id == user.id))
    if status and status.strip():
        base_query = base_query.where(Conversation.status == status.strip())
    total = db.scalar(select(func.count()).select_from(base_query.subquery())) or 0
    rows = db.scalars(base_query.order_by(Conversation.created_at.desc(), Conversation.id.desc()).offset(offset).limit(limit)).all()
    user_ids = {c.patient_id for c in rows} | {c.assigned_staff_id for c in rows if c.assigned_staff_id}
    users_by_id = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
    response.headers["X-Total-Count"] = str(total)
    return [
        {
            "id": c.id,
            "patient_id": c.patient_id,
            "patient_name": users_by_id[c.patient_id].name if c.patient_id in users_by_id else None,
            "assigned_staff_id": c.assigned_staff_id,
            "assigned_staff_name": users_by_id[c.assigned_staff_id].name if c.assigned_staff_id and c.assigned_staff_id in users_by_id else None,
            "status": c.status,
            "created_at": _as_utc(c.created_at),
        }
        for c in rows
    ]


@app.get("/api/conversations/{conversation_id}/messages")
def conversation_messages(conversation_id: int, user: Current, db: DB):
    conv = db.get(Conversation, conversation_id)
    if not conv or (user.role == Role.patient and conv.patient_id != user.id) or (user.role == Role.staff and conv.assigned_staff_id != user.id and conv.status != "handoff"):
        raise HTTPException(status_code=404, detail="Conversation not found")
    rows = db.scalars(select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at, Message.id)).all()
    sender_ids = {m.sender_id for m in rows if m.sender_id is not None}
    senders = {u.id: u for u in db.scalars(select(User).where(User.id.in_(sender_ids))).all()} if sender_ids else {}
    return [
        {
            "id": m.id,
            "sender_id": m.sender_id,
            "sender_role": "bot" if m.sender_id is None else (senders[m.sender_id].role.value if m.sender_id in senders else "patient"),
            "sender_name": "CareBot" if m.sender_id is None else (senders[m.sender_id].name if m.sender_id in senders else None),
            "body": m.body,
            "sources": _parse_sources(m.sources),
            "created_at": _as_utc(m.created_at),
        }
        for m in rows
    ]


@app.post("/api/conversations/{conversation_id}/messages", status_code=201)
def staff_reply(conversation_id: int, data: MessageIn, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if user.role == Role.staff and conv.assigned_staff_id != user.id:
        raise HTTPException(status_code=403, detail="Accept this conversation before replying")
    if conv.status == "resolved":
        raise HTTPException(status_code=409, detail="This conversation is resolved")
    msg = Message(conversation_id=conv.id, sender_id=user.id, body=data.text)
    db.add(msg)
    conv.status = "active"
    if conv.assigned_staff_id is None:
        conv.assigned_staff_id = user.id
    record_audit(db, "conversation.staff_reply", actor=user, target_type="conversation", target_id=conv.id, detail=f"Reply length={len(data.text)}", commit=True)
    whatsapp_delivered = deliver_whatsapp_reply(conv.id, data.text, db)
    return {"conversation_id": conv.id, "sender_id": user.id, "body": data.text, "whatsapp_delivered": whatsapp_delivered}


def deliver_whatsapp_reply(conversation_id: int, text_body: str, db: Session) -> bool | None:
    contact = db.scalar(select(WhatsAppContact).where(WhatsAppContact.conversation_id == conversation_id))
    if not contact:
        return None
    if not settings.whatsapp_access_token or not settings.whatsapp_phone_number_id:
        db.add(
            WhatsAppWebhookEvent(
                message_id=f"out-noconfig-{uuid4().hex}",
                wa_id=contact.wa_id,
                direction="outbound",
                status="not_configured",
                last_error="WhatsApp credentials missing",
            )
        )
        db.commit()
        return False
    try:
        from .whatsapp import send_text
        message_id = send_text(contact.wa_id, text_body)
        db.add(WhatsAppWebhookEvent(message_id=message_id, wa_id=contact.wa_id, direction="outbound", status="sent"))
        db.commit()
        return True
    except Exception as exc:
        db.rollback()
        db.add(
            WhatsAppWebhookEvent(
                message_id=f"out-failed-{uuid4().hex}",
                wa_id=contact.wa_id,
                direction="outbound",
                status="failed",
                last_error=type(exc).__name__[:160],
            )
        )
        db.commit()
        logger.exception("WhatsApp staff reply delivery failed")
        return False


@app.patch("/api/conversations/{conversation_id}/resolve")
def resolve_conversation(conversation_id: int, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    conv = db.get(Conversation, conversation_id)
    if not conv or (user.role == Role.staff and conv.assigned_staff_id != user.id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.status = "resolved"
    record_audit(db, "conversation.resolved", actor=user, target_type="conversation", target_id=conv.id, detail="Conversation resolved", commit=True)
    return {"id": conv.id, "status": conv.status}


@app.post("/api/conversations/{conversation_id}/accept")
def accept_conversation(conversation_id: int, user: Annotated[User, Depends(allow(Role.staff, Role.admin))], db: DB):
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.status == "resolved":
        raise HTTPException(status_code=409, detail="This conversation is already resolved")
    # Atomic conditional update prevents dual-acceptance race condition.
    res = db.execute(
        update(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.status != "resolved",
            or_(Conversation.assigned_staff_id.is_(None), Conversation.assigned_staff_id == user.id),
        )
        .values(assigned_staff_id=user.id, status="active")
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Another staff member owns this conversation")
    record_audit(db, "conversation.accepted", actor=user, target_type="conversation", target_id=conversation_id, detail="Accepted human handoff", commit=True)
    return {"id": conversation_id, "status": "active", "assigned_staff_id": user.id}


@app.get("/api/notifications")
def notifications(user: Current, db: DB):
    items = []
    if user.role in (Role.staff, Role.admin):
        handoffs = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.status == "handoff")) or 0
        pending_appts = db.scalar(select(func.count()).select_from(Appointment).where(Appointment.status == AppointmentStatus.pending)) or 0
        if handoffs > 0:
            items.append({"id": "handoffs", "label": f"{handoffs} handoff{'s' if handoffs != 1 else ''} waiting", "target": "Handoffs" if user.role == Role.staff else "Conversations", "count": handoffs})
        if pending_appts > 0:
            items.append({"id": "appointments", "label": f"{pending_appts} pending appointment{'s' if pending_appts != 1 else ''}", "target": "Appointments", "count": pending_appts})
    if user.role == Role.admin:
        failed_wa = db.scalar(select(func.count()).select_from(WhatsAppWebhookEvent).where(WhatsAppWebhookEvent.status == "failed")) or 0
        error_docs = db.scalar(select(func.count()).select_from(KnowledgeDocument).where(KnowledgeDocument.status == "error")) or 0
        if failed_wa > 0:
            items.append({"id": "wa_failed", "label": f"{failed_wa} failed WhatsApp event{'s' if failed_wa != 1 else ''}", "target": "Settings", "count": failed_wa})
        if error_docs > 0:
            items.append({"id": "kb_error", "label": f"{error_docs} document indexing error{'s' if error_docs != 1 else ''}", "target": "Knowledge base", "count": error_docs})
    if user.role == Role.patient:
        confirmed = db.scalar(select(func.count()).select_from(Appointment).where(Appointment.patient_id == user.id, Appointment.status == AppointmentStatus.confirmed)) or 0
        active_chats = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.patient_id == user.id, Conversation.status == "active")) or 0
        if active_chats > 0:
            items.append({"id": "active_chats", "label": f"{active_chats} active staff conversation{'s' if active_chats != 1 else ''}", "target": "Conversation history", "count": active_chats})
        if confirmed > 0:
            items.append({"id": "confirmed_appts", "label": f"{confirmed} confirmed upcoming visit{'s' if confirmed != 1 else ''}", "target": "My appointments", "count": confirmed})
    return {"total": sum(x["count"] for x in items), "items": items}


def _build_analytics(db: Session) -> dict:
    total_convs = db.scalar(select(func.count()).select_from(Conversation)) or 0
    active_convs = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.status == "active")) or 0
    handoffs = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.status == "handoff")) or 0
    resolved_convs = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.status == "resolved")) or 0
    bot_handled = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.assigned_staff_id.is_(None), Conversation.status != "handoff")) or 0
    escalated_total = db.scalar(select(func.count()).select_from(Conversation).where(or_(Conversation.status == "handoff", Conversation.assigned_staff_id.is_not(None)))) or 0
    handoff_rate = round((escalated_total / total_convs) * 100, 1) if total_convs else 0.0

    today = datetime.now(timezone.utc).date()
    daily = []
    for delta in range(6, -1, -1):
        day = today - timedelta(days=delta)
        start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        conv_cnt = db.scalar(select(func.count()).select_from(Conversation).where(Conversation.created_at >= start, Conversation.created_at < end)) or 0
        appt_cnt = db.scalar(select(func.count()).select_from(Appointment).where(Appointment.created_at >= start, Appointment.created_at < end)) or 0
        daily.append({"date": day.isoformat(), "conversations": conv_cnt, "appointments": appt_cnt})

    return {
        "conversations": total_convs,
        "active_conversations": active_convs,
        "handoffs": handoffs,
        "resolved_conversations": resolved_convs,
        "bot_handled_conversations": bot_handled,
        "handoff_rate_percent": handoff_rate,
        "appointments": db.scalar(select(func.count()).select_from(Appointment)) or 0,
        "confirmed_appointments": db.scalar(select(func.count()).select_from(Appointment).where(Appointment.status == AppointmentStatus.confirmed)) or 0,
        "pending_appointments": db.scalar(select(func.count()).select_from(Appointment).where(Appointment.status == AppointmentStatus.pending)) or 0,
        "completed_appointments": db.scalar(select(func.count()).select_from(Appointment).where(Appointment.status == AppointmentStatus.completed)) or 0,
        "cancelled_appointments": db.scalar(select(func.count()).select_from(Appointment).where(Appointment.status == AppointmentStatus.cancelled)) or 0,
        "knowledge_documents": db.scalar(select(func.count()).select_from(KnowledgeDocument)) or 0,
        "faq_count": db.scalar(select(func.count()).select_from(FAQ).where(FAQ.active.is_(True))) or 0,
        "total_users": db.scalar(select(func.count()).select_from(User)) or 0,
        "patients": db.scalar(select(func.count()).select_from(User).where(User.role == Role.patient)) or 0,
        "staff": db.scalar(select(func.count()).select_from(User).where(User.role == Role.staff)) or 0,
        "daily_activity": daily,
    }


@app.get("/api/analytics")
def analytics(user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    return _build_analytics(db)


@app.get("/api/analytics/export")
def export_analytics(user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    data = _build_analytics(db)
    record_audit(db, "analytics.exported", actor=user, target_type="analytics", detail="Exported CSV summary", commit=True)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["metric", "value"])
    for key, value in data.items():
        if key == "daily_activity":
            continue
        writer.writerow([sanitize_csv_cell(key), sanitize_csv_cell(value)])
    writer.writerow([])
    writer.writerow(["date", "conversations", "appointments"])
    for row in data["daily_activity"]:
        writer.writerow([sanitize_csv_cell(row["date"]), sanitize_csv_cell(row["conversations"]), sanitize_csv_cell(row["appointments"])])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="vital-carebot-analytics.csv"'},
    )


@app.get("/api/admin/audit-logs")
def list_audit_logs(
    user: Annotated[User, Depends(allow(Role.admin))],
    response: Response,
    db: DB,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    action: str | None = Query(default=None, max_length=80),
):
    base_query = select(AuditLog)
    if action and action.strip():
        base_query = base_query.where(AuditLog.action.startswith(action.strip()))
    total = db.scalar(select(func.count()).select_from(base_query.subquery())) or 0
    rows = db.scalars(base_query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).offset(offset).limit(limit)).all()
    response.headers["X-Total-Count"] = str(total)
    return [
        {
            "id": r.id,
            "created_at": _as_utc(r.created_at),
            "actor_id": r.actor_id,
            "actor_role": r.actor_role,
            "action": r.action,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "detail": r.detail,
        }
        for r in rows
    ]


@app.get("/api/admin/audit-logs/export")
def export_audit_logs(
    user: Annotated[User, Depends(allow(Role.admin))],
    db: DB,
    action: str | None = Query(default=None, max_length=80),
    limit: int = Query(1000, ge=1, le=5000),
):
    base_query = select(AuditLog)
    if action and action.strip():
        base_query = base_query.where(AuditLog.action.startswith(action.strip()))
    rows = db.scalars(base_query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)).all()
    record_audit(db, "audit_logs.exported", actor=user, target_type="audit_log", detail=f"rows={len(rows)}", commit=True)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "created_at", "actor_role", "actor_id", "action", "target_type", "target_id", "detail"])
    for r in rows:
        writer.writerow([
            sanitize_csv_cell(r.id),
            sanitize_csv_cell(_as_utc(r.created_at).isoformat()),
            sanitize_csv_cell(r.actor_role),
            sanitize_csv_cell(r.actor_id if r.actor_id is not None else ""),
            sanitize_csv_cell(r.action),
            sanitize_csv_cell(r.target_type or ""),
            sanitize_csv_cell(r.target_id or ""),
            sanitize_csv_cell(r.detail or ""),
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="vital-carebot-audit-logs.csv"'},
    )


@app.get("/api/admin/integrations/email")
def email_status(user: Annotated[User, Depends(allow(Role.admin))]):
    return {"configured": smtp_configured()}


@app.get("/api/admin/integrations/whatsapp")
def whatsapp_status(user: Annotated[User, Depends(allow(Role.admin))]):
    return {
        "configured": bool(settings.whatsapp_verify_token and settings.whatsapp_app_secret and settings.whatsapp_access_token and settings.whatsapp_phone_number_id),
        "graph_version": settings.whatsapp_graph_version,
    }


@app.get("/api/admin/integrations/status")
def integrations_status(user: Annotated[User, Depends(allow(Role.admin))]):
    from . import rag
    return {
        "database": {"dialect": engine.dialect.name, "connected": True},
        "ai_rag": {
            "configured": rag.configured(),
            "embedding_model": settings.embedding_model,
            "llm_model_set": bool(settings.llm_model),
            "distance_metric": settings.rag_distance_metric,
        },
        "email": {"configured": smtp_configured(), "port": settings.email_smtp_port},
        "whatsapp": {
            "configured": bool(settings.whatsapp_verify_token and settings.whatsapp_app_secret and settings.whatsapp_access_token and settings.whatsapp_phone_number_id),
            "webhook_secret_set": bool(settings.whatsapp_app_secret),
            "outbound_credentials_set": bool(settings.whatsapp_access_token and settings.whatsapp_phone_number_id),
            "graph_version": settings.whatsapp_graph_version,
        },
        "rate_limiting": {"enabled": settings.rate_limit_enabled, "backend": "redis" if settings.redis_url else "memory"},
    }


@app.get("/api/whatsapp/webhook")
def whatsapp_verify(mode: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"), challenge: str = Query(alias="hub.challenge")):
    if mode == "subscribe" and settings.whatsapp_verify_token and secrets.compare_digest(token, settings.whatsapp_verify_token):
        return Response(content=challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@app.post("/api/whatsapp/webhook")
async def whatsapp_incoming(
    request: Request,
    background_tasks: BackgroundTasks,
    db: DB,
    signature: str | None = Header(default=None, alias="X-Hub-Signature-256"),
):
    enforce_rate_limit(request, "whatsapp_webhook", settings.rate_limit_webhook_per_minute)
    body = await request.body()
    if not settings.whatsapp_app_secret:
        raise HTTPException(status_code=503, detail="WhatsApp webhook secret is not configured")
    expected = "sha256=" + hmac.new(settings.whatsapp_app_secret.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected):
        record_audit(db, "whatsapp.webhook_invalid_signature", target_type="webhook", detail="Rejected invalid HMAC signature", commit=True)
        raise HTTPException(status_code=403, detail="Invalid webhook signature")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")
    # Queue event processing in the background so Meta receives an immediate 200 ACK.
    background_tasks.add_task(process_whatsapp_events, payload)
    return {"accepted": True, "queued": True}


def process_whatsapp_events(payload: dict) -> int:
    from .whatsapp import incoming_text_messages, send_text
    processed = 0
    max_retries = max(1, int(settings.whatsapp_max_retries))
    with SessionLocal() as db:
        for event in incoming_text_messages(payload):
            if event.get("status_event"):
                receipt = db.get(WhatsAppWebhookEvent, event["message_id"])
                if receipt:
                    receipt.status = event["status"]
                    if event["status"] == "failed":
                        receipt.last_error = event.get("last_error") or "WhatsApp delivery failed"
                    elif event["status"] in {"sent", "delivered", "read"}:
                        receipt.last_error = None
                    db.commit()
                processed += 1
                continue
            if event.get("unsupported_event"):
                if not db.get(WhatsAppWebhookEvent, event["message_id"]):
                    db.add(
                        WhatsAppWebhookEvent(
                            message_id=event["message_id"],
                            wa_id=event["wa_id"],
                            direction="inbound",
                            status="unsupported",
                            last_error=f"type={event.get('message_type', 'unknown')}"[:160],
                            attempt_count=1,
                        )
                    )
                    try:
                        db.commit()
                    except IntegrityError:
                        db.rollback()
                continue
            if not event["text"]:
                continue
            existing = db.get(WhatsAppWebhookEvent, event["message_id"])
            if existing and (existing.status != "failed" or existing.attempt_count >= max_retries):
                continue
            contact = db.get(WhatsAppContact, event["wa_id"])
            if existing:
                event_record = existing
                event_record.attempt_count = (existing.attempt_count or 1) + 1
                event_record.status = "received" if contact else "unlinked"
                event_record.last_error = None
                db.commit()
            else:
                event_record = WhatsAppWebhookEvent(
                    message_id=event["message_id"],
                    wa_id=event["wa_id"],
                    direction="inbound",
                    status="received" if contact else "unlinked",
                    attempt_count=1,
                )
                db.add(event_record)
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    continue
            if not contact:
                processed += 1
                continue
            patient = db.get(User, contact.patient_id)
            if not patient or not patient.active:
                event_record.status = "unlinked"
                event_record.last_error = "Patient account unavailable"
                db.commit()
                processed += 1
                continue
            try:
                conversation = db.get(Conversation, contact.conversation_id) if contact.conversation_id else None
                if conversation and conversation.status in ("handoff", "active"):
                    db.add(Message(conversation_id=conversation.id, sender_id=patient.id, body=event["text"]))
                    event_record.status = "processed"
                    event_record.last_error = None
                    db.commit()
                    processed += 1
                    continue
                if conversation and conversation.status == "resolved":
                    contact.conversation_id = None
                    db.commit()
                result = _process_chat_message(MessageIn(text=event["text"], conversation_id=contact.conversation_id), patient, db)
                contact.conversation_id = result["conversation_id"]
                event_record.status = "processed"
                event_record.last_error = None
                db.commit()
            except Exception as exc:
                db.rollback()
                failed_record = db.get(WhatsAppWebhookEvent, event["message_id"])
                if failed_record:
                    failed_record.status = "failed"
                    failed_record.last_error = type(exc).__name__[:160]
                    db.commit()
                logger.exception("WhatsApp inbound message processing failed")
                continue
            if settings.whatsapp_access_token and settings.whatsapp_phone_number_id and result.get("reply"):
                try:
                    message_id = send_text(event["wa_id"], result["reply"])
                    db.add(WhatsAppWebhookEvent(message_id=message_id, wa_id=event["wa_id"], direction="outbound", status="sent"))
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    db.add(
                        WhatsAppWebhookEvent(
                            message_id=f"out-failed-{uuid4().hex}",
                            wa_id=event["wa_id"],
                            direction="outbound",
                            status="failed",
                            last_error=type(exc).__name__[:160],
                        )
                    )
                    db.commit()
                    logger.exception("WhatsApp chatbot reply delivery failed")
            elif result.get("reply"):
                db.add(
                    WhatsAppWebhookEvent(
                        message_id=f"out-noconfig-{uuid4().hex}",
                        wa_id=event["wa_id"],
                        direction="outbound",
                        status="not_configured",
                        last_error="WhatsApp credentials missing",
                    )
                )
                db.commit()
            processed += 1
    return processed


@app.get("/api/admin/whatsapp/contacts")
def list_whatsapp_contacts(user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    rows = db.scalars(select(WhatsAppContact).order_by(WhatsAppContact.created_at.desc()).limit(200)).all()
    patient_ids = {c.patient_id for c in rows}
    patients = {u.id: u for u in db.scalars(select(User).where(User.id.in_(patient_ids))).all()} if patient_ids else {}
    return [
        {
            "wa_id": c.wa_id,
            "patient_id": c.patient_id,
            "patient_name": patients[c.patient_id].name if c.patient_id in patients else None,
            "patient_email": patients[c.patient_id].email if c.patient_id in patients else None,
            "conversation_id": c.conversation_id,
            "created_at": _as_utc(c.created_at),
        }
        for c in rows
    ]


@app.post("/api/admin/whatsapp/contacts", status_code=201)
def link_whatsapp_contact(data: WhatsAppContactIn, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    patient = db.get(User, data.patient_id)
    if not patient or patient.role != Role.patient:
        raise HTTPException(status_code=404, detail="Patient account not found")
    contact = db.get(WhatsAppContact, data.wa_id)
    if contact:
        contact.patient_id = patient.id
    else:
        db.add(WhatsAppContact(wa_id=data.wa_id, patient_id=patient.id))
    record_audit(db, "whatsapp.contact_linked", actor=user, target_type="whatsapp_contact", target_id=data.wa_id, detail=f"patient_id={patient.id}", commit=True)
    return {"wa_id": data.wa_id, "patient_id": patient.id, "linked": True}


@app.delete("/api/admin/whatsapp/contacts/{wa_id}", status_code=204)
def unlink_whatsapp_contact(wa_id: str, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    contact = db.get(WhatsAppContact, wa_id)
    if not contact:
        raise HTTPException(status_code=404, detail="WhatsApp contact not found")
    patient_id = contact.patient_id
    db.delete(contact)
    record_audit(db, "whatsapp.contact_unlinked", actor=user, target_type="whatsapp_contact", target_id=wa_id, detail=f"patient_id={patient_id}", commit=True)
    return Response(status_code=204)


@app.get("/api/admin/whatsapp/events")
def list_whatsapp_events(user: Annotated[User, Depends(allow(Role.admin))], db: DB, limit: int = Query(50, ge=1, le=200)):
    rows = db.scalars(select(WhatsAppWebhookEvent).order_by(WhatsAppWebhookEvent.updated_at.desc()).limit(limit)).all()
    return [
        {
            "message_id": e.message_id,
            "wa_id": e.wa_id,
            "direction": e.direction,
            "status": e.status,
            "last_error": e.last_error,
            "attempt_count": e.attempt_count,
            "updated_at": _as_utc(e.updated_at),
        }
        for e in rows
    ]


@app.get("/api/admin/users", response_model=list[UserOut])
def admin_users(
    user: Annotated[User, Depends(allow(Role.admin))],
    response: Response,
    db: DB,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    role: Role | None = Query(default=None),
    active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
):
    base_query = select(User)
    if role:
        base_query = base_query.where(User.role == role)
    if active is not None:
        base_query = base_query.where(User.active.is_(active))
    if search and search.strip():
        needle = f"%{search.strip().lower()}%"
        base_query = base_query.where(or_(func.lower(User.name).like(needle), func.lower(User.email).like(needle)))
    total = db.scalar(select(func.count()).select_from(base_query.subquery())) or 0
    rows = db.scalars(base_query.order_by(User.created_at.desc(), User.id.desc()).offset(offset).limit(limit)).all()
    response.headers["X-Total-Count"] = str(total)
    return rows


@app.patch("/api/admin/users/{user_id}/status", response_model=UserOut)
def update_user_status(user_id: int, data: UserStatusIn, admin: Annotated[User, Depends(allow(Role.admin))], db: DB):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == admin.id and not data.active:
        raise HTTPException(status_code=409, detail="You cannot deactivate your own admin account")
    target.active = data.active
    if not data.active:
        revoke_user_sessions(target, db)
    action = "user.activated" if data.active else "user.deactivated"
    record_audit(db, action, actor=admin, target_type="user", target_id=target.id, detail=f"role={target.role.value}", commit=True)
    db.refresh(target)
    return target


@app.post("/api/admin/staff", response_model=UserOut, status_code=201)
def create_staff(data: StaffIn, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    email = data.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    staff_user = User(name=data.name.strip(), email=email, password_hash=password_hash.hash(data.password), role=Role.staff)
    db.add(staff_user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists") from exc
    db.refresh(staff_user)
    record_audit(db, "staff.created", actor=user, target_type="user", target_id=staff_user.id, detail="Staff account created", commit=True)
    if smtp_configured():
        issue_one_time_email(staff_user, "email_verify", db)
    return staff_user


@app.get("/api/faqs")
def list_faqs(db: DB):
    return [{"id": f.id, "question": f.question, "answer": f.answer, "active": f.active} for f in db.scalars(select(FAQ).where(FAQ.active.is_(True)).order_by(FAQ.id)).all()]


@app.get("/api/admin/faqs")
def list_admin_faqs(user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    return [
        {
            "id": f.id,
            "question": f.question,
            "answer": f.answer,
            "active": f.active,
            "updated_at": _as_utc(f.updated_at) if f.updated_at else None,
        }
        for f in db.scalars(select(FAQ).order_by(FAQ.id.desc())).all()
    ]


@app.post("/api/admin/faqs", status_code=201)
def create_faq(data: FAQIn, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    faq = FAQ(question=data.question.strip(), answer=data.answer.strip(), active=data.active)
    db.add(faq)
    db.commit()
    db.refresh(faq)
    record_audit(db, "faq.created", actor=user, target_type="faq", target_id=faq.id, detail="FAQ added", commit=True)
    return {"id": faq.id, "question": faq.question, "answer": faq.answer, "active": faq.active}


@app.patch("/api/admin/faqs/{faq_id}")
def update_faq(faq_id: int, data: FAQUpdateIn, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    faq = db.get(FAQ, faq_id)
    if not faq:
        raise HTTPException(status_code=404, detail="FAQ not found")
    if data.question is not None:
        faq.question = data.question.strip()
    if data.answer is not None:
        faq.answer = data.answer.strip()
    if data.active is not None:
        faq.active = data.active
    faq.updated_at = datetime.now(timezone.utc)
    record_audit(db, "faq.updated", actor=user, target_type="faq", target_id=faq.id, detail=f"active={faq.active}", commit=True)
    db.refresh(faq)
    return {"id": faq.id, "question": faq.question, "answer": faq.answer, "active": faq.active}


@app.delete("/api/admin/faqs/{faq_id}", status_code=204)
def delete_faq(faq_id: int, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    faq = db.get(FAQ, faq_id)
    if not faq:
        raise HTTPException(status_code=404, detail="FAQ not found")
    db.delete(faq)
    record_audit(db, "faq.deleted", actor=user, target_type="faq", target_id=faq_id, detail="FAQ deleted", commit=True)
    return Response(status_code=204)


def knowledge_file_path(stored_name: str) -> Path:
    from .rag import data_root
    root = (data_root() / "uploads").resolve()
    path = (root / stored_name).resolve()
    if path.parent != root:
        raise HTTPException(status_code=400, detail="Invalid document path")
    return path


def _index_knowledge_background(document_id: str, replace: bool = False) -> None:
    """Background worker to index uploaded documents without blocking the HTTP request."""
    from . import rag

    with SessionLocal() as db:
        record = db.get(KnowledgeDocument, document_id)
        if not record:
            return
        try:
            count = rag.index_document(knowledge_file_path(record.stored_name), record.id, record.filename, replace=replace)
            record.status = "indexed"
            record.chunk_count = count
            db.commit()
        except Exception:
            db.rollback()
            rec = db.get(KnowledgeDocument, document_id)
            if rec:
                rec.status = "error"
                db.commit()
            logger.exception("Background knowledge document indexing failed")


def index_knowledge_record(record: KnowledgeDocument, db: Session, replace: bool = False) -> dict:
    from . import rag

    if not rag.configured():
        record.status = "pending_configuration"
        if not replace:
            record.chunk_count = 0
        db.commit()
        return {"id": record.id, "filename": record.filename, "status": record.status, "chunk_count": record.chunk_count}
    try:
        record.status = "indexing"
        db.commit()
        count = rag.index_document(knowledge_file_path(record.stored_name), record.id, record.filename, replace=replace)
        record.status = "indexed"
        record.chunk_count = count
        db.commit()
    except ValueError as exc:
        db.rollback()
        record = db.get(KnowledgeDocument, record.id)
        if record:
            record.status = "error"
            db.commit()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        record = db.get(KnowledgeDocument, record.id)
        if record:
            record.status = "error"
            db.commit()
        logger.exception("Knowledge document indexing failed")
        raise HTTPException(status_code=502, detail="Document was saved, but indexing failed. Check AI provider configuration and retry.") from exc
    return {"id": record.id, "filename": record.filename, "status": record.status, "chunk_count": record.chunk_count}


@app.get("/api/admin/knowledge")
def list_knowledge(user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    rows = db.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc())).all()
    return [
        {
            "id": row.id,
            "filename": row.filename,
            "status": row.status,
            "chunk_count": row.chunk_count,
            "created_at": _as_utc(row.created_at),
        }
        for row in rows
    ]


@app.post("/api/admin/knowledge", status_code=201)
async def upload_knowledge(
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(allow(Role.admin))],
    db: DB,
    upload: UploadFile = File(...),
    sync: bool = Query(default=False),
):
    if not upload.filename:
        raise HTTPException(status_code=422, detail="A filename is required")
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in (".pdf", ".docx"):
        raise HTTPException(status_code=415, detail="Only PDF and DOCX files are supported")
    max_bytes = settings.rag_max_upload_mb * 1024 * 1024
    payload = await upload.read(max_bytes + 1)
    if not payload or len(payload) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File must be smaller than {settings.rag_max_upload_mb} MB")
    if suffix == ".pdf" and not payload.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="The file does not contain a valid PDF signature")
    if suffix == ".docx":
        from .rag import validate_docx_bytes
        try:
            validate_docx_bytes(payload)
        except ValueError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc
    display_name = Path(upload.filename).name[:255]
    doc_id = str(uuid4())
    stored_name = f"{doc_id}{suffix}"
    file_path = knowledge_file_path(stored_name)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(payload)
    record = KnowledgeDocument(id=doc_id, filename=display_name, stored_name=stored_name, status="pending")
    db.add(record)
    db.commit()
    db.refresh(record)
    record_audit(db, "knowledge.uploaded", actor=user, target_type="knowledge_document", target_id=doc_id, detail=f"filename={display_name}", commit=True)
    from . import rag
    if not rag.configured() or sync:
        return index_knowledge_record(record, db)
    record.status = "indexing"
    db.commit()
    background_tasks.add_task(_index_knowledge_background, record.id, False)
    return {"id": record.id, "filename": record.filename, "status": record.status, "chunk_count": record.chunk_count}


@app.post("/api/admin/knowledge/{document_id}/reprocess")
def reprocess_knowledge(
    document_id: str,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(allow(Role.admin))],
    db: DB,
    sync: bool = Query(default=False),
):
    record = db.get(KnowledgeDocument, document_id)
    if not record or not knowledge_file_path(record.stored_name).is_file():
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    record_audit(db, "knowledge.reprocessed", actor=user, target_type="knowledge_document", target_id=document_id, detail="Reprocess triggered", commit=True)
    from . import rag
    if not rag.configured() or sync:
        return index_knowledge_record(record, db, replace=True)
    record.status = "indexing"
    db.commit()
    background_tasks.add_task(_index_knowledge_background, record.id, True)
    return {"id": record.id, "filename": record.filename, "status": record.status, "chunk_count": record.chunk_count}


@app.delete("/api/admin/knowledge/{document_id}", status_code=204)
def delete_knowledge(document_id: str, user: Annotated[User, Depends(allow(Role.admin))], db: DB):
    record = db.get(KnowledgeDocument, document_id)
    if not record:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    try:
        from . import rag
        rag.remove_document(record.id)
    except ImportError:
        logger.warning("RAG vector store unavailable while deleting document vectors")
    file_path = knowledge_file_path(record.stored_name)
    if file_path.is_file():
        file_path.unlink()
    filename = record.filename
    db.delete(record)
    record_audit(db, "knowledge.deleted", actor=user, target_type="knowledge_document", target_id=document_id, detail=f"filename={filename}", commit=True)
    return Response(status_code=204)
