# featureos:sign-in-code@1.0.0 featureos:multi-smtp@1.0.0
"""Environment-level configuration (secrets and infrastructure).

Runtime-tunable operational options (models, limits, retention) live in the database
(`app_settings`) so the super admin can change them in the UI. The scoring model is fixed
in code (`app/matching/config.py`). Secrets such as API keys are only read from the environment and are never
returned by the API.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    # Production by default: the startup checks (a real JWT_SECRET, a strong super admin password) always apply
    # unless ENVIRONMENT=development is set explicitly.
    environment: str = "production"
    database_url: str = "postgresql+psycopg://ats:ats@127.0.0.1:5433/ats"

    # Security
    jwt_secret: str = Field(default="change-me-in-production", min_length=16)
    jwt_expiry_minutes: int = 60 * 10
    # Sign-in cookies are only sent over HTTPS by default. Browsers also accept them on http://localhost
    # (Chrome, Edge, Firefox), so local development works with the default too.
    cookie_secure: bool = True
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # Address users open the app at. Used for the Google sign-in redirect URI.
    public_app_url: str = "http://localhost:5173"
    # Key for encrypting stored credentials (Gmail client secret / tokens). When empty it is
    # derived from JWT_SECRET; changing either then requires reconnecting Gmail.
    credentials_key: str | None = None
    # Limits on sign-in attempts and on requests that start AI work (app/services/rate_limit.py). Leave on;
    # switching them off is for emergencies only.
    rate_limits_enabled: bool = True
    # "Try another way": sign in with a 6-digit code sent by email (app/services/login_code.py). On by default; it is
    # offered once an outgoing mail server is set up in Settings (always in development). false switches it off.
    sign_in_code_enabled: bool = True
    # Outgoing mail (featureos:multi-smtp@1.0.0): every 15 minutes the worker checks the active mail servers that have
    # not been used for a while, so a dead server is noticed before a real email waits out its timeout. false = off.
    smtp_health_check_enabled: bool = True

    # The super admin (exactly one). When both are set, the account is kept in line with these values on
    # every start: created if missing, password updated when it changes here, and a different email
    # hands the role over (the previous super admin becomes a recruiter). ADMIN_* are accepted aliases.
    super_admin_email: str | None = Field(default=None, validation_alias=AliasChoices("SUPER_ADMIN_EMAIL", "ADMIN_EMAIL"))
    super_admin_password: str | None = Field(default=None, validation_alias=AliasChoices("SUPER_ADMIN_PASSWORD", "ADMIN_PASSWORD"))
    super_admin_name: str | None = Field(default=None, validation_alias=AliasChoices("SUPER_ADMIN_NAME", "ADMIN_NAME"))

    @property
    def super_admin_from_env(self) -> bool:
        """True when the super admin's credentials are managed in the environment (.env)."""
        return bool((self.super_admin_email or "").strip() and (self.super_admin_password or ""))

    # Storage
    storage_dir: Path = BACKEND_DIR / "storage"

    # AI provider (OpenAI-compatible). The API key and endpoint are set by the super admin in Settings → AI &
    # processing (stored encrypted). OPENAI_API_KEY / OPENAI_BASE_URL here are only read once, on the first start, to
    # move an existing key into Settings (app/services/ai_credentials.py); after that they are ignored.
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    ai_timeout_seconds: float = 90.0
    ai_max_retries: int = 4

    # Worker. How many jobs run at once and how many AI requests run at once are set by the super admin
    # (Settings → AI & processing, stored in the database). WORKER_THREADS / AI_MAX_CONCURRENCY in the
    # environment are only read once, to seed those settings on a database that does not have them yet.
    run_worker_in_api: bool = True
    worker_threads: int | None = None
    ai_max_concurrency: int | None = None
    worker_poll_seconds: float = 1.0

    @field_validator("worker_threads", "ai_max_concurrency", mode="before")
    @classmethod
    def _blank_is_unset(cls, v):
        # "WORKER_THREADS=" left blank in an environment file means "not set", not an error.
        return None if isinstance(v, str) and not v.strip() else v

    # Embeddings are fixed in code: every stored vector, the database columns and the calibrated scoring
    # model depend on them, so they are not configurable (EMBEDDING_* in the environment is ignored).
    @property
    def embedding_model(self) -> str:
        return EMBEDDING_MODEL

    @property
    def embedding_dimensions(self) -> int:
        return EMBEDDING_DIMENSIONS

    # Optional ClamAV daemon for malware scanning (clamd INSTREAM over TCP)
    clamav_host: str | None = None
    clamav_port: int = 3310


@lru_cache
def get_settings() -> Settings:
    return Settings()
