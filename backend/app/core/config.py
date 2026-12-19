import os
from functools import lru_cache
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


def _derive_sync_url(async_url: str) -> str:
    value = async_url.strip()
    if value.startswith("sqlite+aiosqlite://"):
        return value.replace("sqlite+aiosqlite://", "sqlite://", 1)
    if value.startswith("postgresql+asyncpg://"):
        return value.replace("postgresql+asyncpg://", "postgresql://", 1)
    if value.startswith("postgres://"):
        return value.replace("postgres://", "postgresql://", 1)
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).parent.parent.parent / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "Reverse API Engineer"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    API_PREFIX: str = "/api/v1"

    # Server
    HOST: str = "127.0.0.1"
    PORT: int = 8000

    # Database
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./reverse_api_engineer.db")
    SYNC_DATABASE_URL: str = ""
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20

    # Supabase
    SUPABASE_URL: str = ""
    SUPABASE_KEY: str = ""
    SUPABASE_SERVICE_KEY: str = ""

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Celery
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    # Security
    SECRET_KEY: str = os.getenv(
        "SECRET_KEY",
        "reverse-api-engineer-jwt-secret-key-development-mode-min-32-chars",
    )
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    CORS_ALLOW_CREDENTIALS: bool = True
    CORS_ALLOW_METHODS: list[str] = ["*"]
    CORS_ALLOW_HEADERS: list[str] = ["*"]

    # CLI Execution
    CLI_BINARY: str = "reverse-api-engineer"
    CLI_EXECUTABLE_PATH: str = "reverse-api-engineer"
    CLI_WORKING_DIR: str = str(Path(__file__).parent.parent.parent / "storage" / "temp")
    CLI_TIMEOUT_SECONDS: int = 3600
    MAX_RUN_TIMEOUT_SECONDS: int = 600
    MAX_CONCURRENT_JOBS: int = 3
    USE_IN_MEMORY_WORKER: bool = False

    # Browser/Playwright
    PLAYWRIGHT_BROWSERS_PATH: str = ""
    BROWSER_PROVIDER: str = "playwright"

    # AI Providers & Free Local/OpenCode SDK defaults
    RAE_SDK: str = "opencode"  # "opencode" (free default), "claude", "copilot", "cursor", "codex", "hermes"
    RAE_OPENCODE_PROVIDER: str = "opencode"  # "opencode" or "ollama"
    RAE_OPENCODE_MODEL: str = "big-pickle"
    RAE_OPENCODE_BASE_URL: str = "http://127.0.0.1:4096"
    RAE_OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    ANTHROPIC_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    OPENROUTER_API_KEY: Optional[str] = None

    # Storage
    STORAGE_ROOT: Path = Path(__file__).parent.parent.parent / "storage"
    ARTIFACT_STORAGE_PATH: str = str(Path(__file__).parent.parent.parent / "storage" / "artifacts")
    MAX_UPLOAD_SIZE_MB: int = 100
    MAX_PROJECT_STORAGE_GB: int = 10

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"

    def model_post_init(self, __context) -> None:
        if not self.SYNC_DATABASE_URL:
            self.SYNC_DATABASE_URL = _derive_sync_url(self.DATABASE_URL)
        self.STORAGE_ROOT = Path(self.STORAGE_ROOT).resolve()
        self.STORAGE_ROOT.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
