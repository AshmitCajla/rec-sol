from pydantic import field_validator
from pydantic_settings import BaseSettings
from functools import lru_cache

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
    login_failures_per_account: int = 10  # per 15 minutes, across all IPs
    metrics_token: str = ""  # bearer token for /api/metrics; required outside development/test

    # Data retention in days; 0 disables purging for that category. See docs/DATA_PRIVACY.md.
    retention_resume_days: int = 180
    retention_transcript_days: int = 365
    retention_proctoring_days: int = 90
    retention_recording_days: int = 90
    # Session recordings (camera + conversation audio, and the shared screen in strict mode), stored in Postgres.
    recording_enabled: bool = True
    recording_max_chunk_bytes: int = 4 * 1024 * 1024
    recording_max_candidate_mb: int = 150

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

    model_config = {"env_file": ".env", "extra": "ignore"}

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, v: str) -> str:
        # Hosting providers (Render, Heroku) hand out postgres:// URLs; SQLAlchemy async needs the asyncpg driver.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+asyncpg://" + v[len(prefix):]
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
            if self.app_base_url.startswith("http://localhost"):
                raise RuntimeError("APP_BASE_URL must be the public frontend URL (it is used in invitation links)")


@lru_cache
def get_settings() -> Settings:
    return Settings()
