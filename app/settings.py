from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every setting comes from environment variables or the .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://contribpilot:contribpilot@localhost:5432/contribpilot"
    redis_url: str = "redis://localhost:6379/0"
    mongo_url: str = "mongodb://localhost:27017"
    mongo_db: str = "contribpilot"

    llm_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    llm_timeout_seconds: int = 60

    embedding_provider: str = "fastembed"
    rerank_enabled: bool = True

    github_client_id: str = ""
    github_client_secret: str = ""
    github_owner_login: str = ""
    github_api_url: str = "https://api.github.com"

    sandbox_mode: str = "github"
    sandbox_repo: str = ""
    sandbox_workflow: str = "sandbox.yml"

    jwt_secret: str = ""
    jwt_minutes: int = 720
    token_encryption_key: str = ""
    sandbox_callback_secret: str = ""
    tick_secret: str = ""

    public_api_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:5173"

    rules_path: str = "config/rules.yaml"
    run_background_worker: bool = True


@lru_cache
def get_settings() -> Settings:
    """Return one shared Settings object."""
    return Settings()
