from pydantic import field_validator
from pydantic_settings import BaseSettings
from functools import lru_cache

MAX_RECORDING_RETENTION_DAYS = 10
WEAK_SECRETS = {"", "change-me-in-production", "your-secret-key-change-in-production", "secret"}


class Settings(BaseSettings):
    app_name: str = "Rec-sol"
    environment: str = "development"  # development | test | production
    debug: bool = False

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/recsol"
    # Per-process budget. Total = instances * workers * (pool + overflow) must stay below
    # Postgres max_connections (or PgBouncer's pool), see docs/DEPLOYMENT.md.
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_disable_prepared_statements: bool = False  # required behind PgBouncer transaction pooling

    redis_url: str = ""  # empty = single-process fallbacks (development only)
    redis_max_connections: int = 50  # per process

    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    candidate_token_hours: int = 24
    invite_ttl_days: int = 14
    reminder_interval_minutes: int = 15  # how often the jobs worker looks for due candidate reminders
    login_failures_per_account: int = 10  # per 15 minutes, across all IPs
    metrics_token: str = ""  # bearer token for /api/metrics; required outside development/test

    # Data retention in days; 0 disables purging for that category. See docs/DATA_PRIVACY.md.
    retention_resume_days: int = 180
    retention_transcript_days: int = 365
    retention_proctoring_days: int = 90
    # Session recording media (camera, screen, microphone + interviewer audio). STRICT: default 7 days, at most 10.
    # Organisations may choose a shorter or equal period (1..RECORDING_RETENTION_DAYS) in settings; never longer.
    recording_retention_days: int = 7
    recording_enabled: bool = True
    # Local disk is not durable on most hosts (Render's free disk is wiped on every deploy). Outside development/test,
    # recording with MEDIA_STORAGE_BACKEND=local is OFF unless this is set, and it is then reported as demo storage.
    media_ephemeral_ok: bool = False
    recording_max_chunk_bytes: int = 4 * 1024 * 1024
    recording_max_candidate_mb: int = 400
    # What happens to media already captured when a candidate ends the interview early: delete | retain.
    # Withdrawing consent to recording always deletes it. Disclosed in the consent text either way.
    recording_on_withdrawal: str = "delete"
    # A segment that receives no chunk for this long is closed as partial (browser crashed, tab closed).
    recording_abandon_minutes: int = 30
    # Private media storage: local (filesystem, development/single host) | s3 (any S3-compatible bucket).
    media_storage_backend: str = "local"
    media_local_dir: str = "var/media"
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint_url: str = ""  # for R2/MinIO; empty for AWS
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_prefix: str = "recordings/"
    # Header asked of the bucket on every write. AWS S3 and R2 support AES256; some self-hosted stores do not, so it
    # can be emptied. Chunks are always encrypted by the application first (AES-256-GCM with MEDIA_ENCRYPTION_KEY).
    s3_server_side_encryption: str = "AES256"
    # 32-byte key (base64) for AES-256-GCM encryption of every media chunk before it is stored. Required in
    # production. Rotating it makes existing media unreadable (it expires within 10 days anyway).
    media_encryption_key: str = ""
    media_url_ttl_seconds: int = 300  # signed playback URLs
    # In-process scheduler interval for retention/cleanup when the jobs worker runs (minutes).
    cleanup_interval_minutes: int = 60
    consent_policy_version: str = "2026-12-20.2"

    llm_provider: str = "live"  # live | mock (mock is refused in production)
    llm_mock_latency_ms: int = 0
    llm_max_concurrency: int = 20  # global across instances when Redis is configured
    llm_queue_timeout_seconds: float = 20.0
    llm_request_timeout_seconds: float = 30.0

    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    # Output budget per LLM call. Providers count the requested budget against per-minute token limits (Groq free
    # tier: 8000 TPM), so interview turns keep a small budget and only long documents get the large one.
    llm_max_tokens: int = 2048
    # Blueprint drafts and evaluations need ~2-4k output tokens; 2048 truncated their JSON in production.
    llm_max_tokens_long: int = 4096

    openrouter_api_key: str = ""
    openrouter_model: str = "google/gemma-4-31b-it:free"

    # Gnani (Vachana) speech APIs, per https://docs.gnani.ai (auth header X-API-Key-ID).
    gnani_api_key: str = ""
    gnani_base_url: str = "https://api.vachana.ai"
    gnani_stt_model: str = "prisma-v3.0"
    gnani_stt_language: str = "en-IN"
    gnani_stt_format: str = "transcribe"
    gnani_tts_model: str = "timbre-v3.0"
    gnani_tts_voice: str = "Sunaina"  # documented as recommended for en-IN on timbre-v3.0
    gnani_tts_language: str = "en-IN"
    gnani_tts_sample_rate: int = 24000
    # The docs show 429 "Only 1 active request is allowed at a time"; the real limit depends on the plan.
    gnani_stt_concurrency: int = 1
    gnani_tts_concurrency: int = 1
    gnani_timeout_seconds: float = 30
    # rest: one request per finished answer (verified live 2026-12-20) | stream: wss://.../stt/v3/stream
    # (implemented to the protocol of Gnani's official client; NOT verified against the live service).
    gnani_stt_mode: str = "rest"
    # sse: /api/v1/tts/sse chunks, played as they arrive (verified live 2026-12-20: first audio ~0.35 s vs ~1.6 s
    # for a whole WAV) | rest: one WAV per turn. If a stream yields nothing, the browser reads the text aloud itself.
    gnani_tts_mode: str = "sse"
    # Reasoning effort for LLM calls during a live turn (Groq gpt-oss); empty = provider default.
    interview_reasoning_effort: str = "low"
    # Circuit breaker: after this many consecutive provider failures, skip the provider for the cool-down.
    provider_breaker_failures: int = 3
    provider_breaker_cooldown_seconds: int = 30
    gnani_queue_timeout_seconds: float = 20

    max_ws_sessions: int = 20000  # global when Redis is configured, otherwise per process
    resume_parse_concurrency: int = 4
    resume_max_attempts: int = 3
    ocr_enabled: bool = True
    ocr_tessdata: str = ""  # path to tessdata; auto-detected from common locations when empty

    # Email: console (log only) | file (write .eml to email_outbox_dir) | smtp
    email_backend: str = "file"
    # Demo deployments without SMTP: invitations are never sent; their status stays "captured" (never "sent"),
    # and recruiters share the invite link shown in the dashboard instead. Must be set explicitly.
    email_disabled_ok: bool = False
    email_outbox_dir: str = "var/outbox"
    email_from: str = "Rec-sol <no-reply@localhost>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    app_base_url: str = "http://localhost:3000"  # used to build links in emails
    trust_proxy_headers: bool = False
    trusted_proxy_hops: int = 1  # proxies we run in front of the app; the client IP is that many entries from the right

    cors_origins: list[str] = ["http://localhost:3000"]
    # Recruiter refresh tokens live in an httpOnly cookie. Cross-site deployments (frontend and API on different
    # sites) need SameSite=None with Secure; same-site deployments should use lax.
    refresh_cookie_samesite: str = "lax"
    refresh_cookie_secure: bool = False

    model_config = {"env_file": ".env", "extra": "ignore"}

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, v: str) -> str:
        # Hosting providers (Render, Heroku) hand out postgres:// URLs; SQLAlchemy async needs the asyncpg driver.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+asyncpg://" + v[len(prefix):]
        return v

    @field_validator("recording_retention_days")
    @classmethod
    def _media_retention(cls, v: int) -> int:
        if not 1 <= v <= MAX_RECORDING_RETENTION_DAYS:
            raise ValueError(f"RECORDING_RETENTION_DAYS must be between 1 and {MAX_RECORDING_RETENTION_DAYS}")
        return v

    @field_validator("recording_on_withdrawal")
    @classmethod
    def _withdrawal_policy(cls, v: str) -> str:
        if v not in ("delete", "retain"):
            raise ValueError("RECORDING_ON_WITHDRAWAL must be delete or retain")
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def validate_runtime(self) -> None:
        if self.environment != "development" and self.environment != "test":
            if self.jwt_secret_key in WEAK_SECRETS or len(self.jwt_secret_key) < 32:
                raise RuntimeError("JWT_SECRET_KEY is missing or weak; set a random value of 32+ characters")
            if self.llm_provider == "mock":
                raise RuntimeError("LLM_PROVIDER=mock is not allowed outside development/test")
            if not self.redis_url:
                raise RuntimeError("REDIS_URL is required outside development/test")
            if (self.email_backend != "smtp" or not self.smtp_host) and not (
                    self.email_disabled_ok and self.email_backend == "console"):
                # 'file' and 'console' never send anything; recruiters would believe invitations went out.
                raise RuntimeError("Outside development/test set EMAIL_BACKEND=smtp and SMTP_HOST "
                                   "(or, for a demo, EMAIL_BACKEND=console with EMAIL_DISABLED_OK=true)")
            if self.recording_enabled and (self.media_storage_backend == "s3" or self.media_ephemeral_ok) \
                    and not self.media_encryption_key:
                raise RuntimeError("MEDIA_ENCRYPTION_KEY is required for recordings outside development/test")
            if self.media_storage_backend == "s3" and not self.s3_bucket:
                raise RuntimeError("S3_BUCKET is required when MEDIA_STORAGE_BACKEND=s3")
            if self.app_base_url.startswith("http://localhost"):
                raise RuntimeError("APP_BASE_URL must be the public frontend URL (it is used in invitation links)")


@lru_cache
def get_settings() -> Settings:
    return Settings()
