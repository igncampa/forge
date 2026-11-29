from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "dev"
    data_dir: Path = Path("./data")
    database_url: str = ""
    redis_url: str = ""
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_keys: str = Field(default="dev-admin-key", description="Comma-separated API keys")
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "gpt-4.1-mini"
    llm_review_model: str = "gpt-4.1-mini"
    embedding_model: str = "text-embedding-3-small"
    log_level: str = "INFO"
    # Optional Cloudflare Access JWT auth. Enabled only when team domain and AUD are set.
    cf_access_team_domain: str = ""
    cf_access_aud: str = ""
    cf_access_allowed_emails: str = ""

    @model_validator(mode="after")
    def _default_sqlite_url(self) -> Settings:
        if not self.database_url.strip():
            db_path = (self.data_dir / "forge.db").resolve()
            self.database_url = f"sqlite+aiosqlite:///{db_path}"
        return self

    @property
    def api_key_list(self) -> list[str]:
        return [k.strip() for k in self.api_keys.split(",") if k.strip()]

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def repos_dir(self) -> Path:
        return self.data_dir / "repos"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def org_templates_dir(self) -> Path:
        return self.data_dir / "org" / "templates"

    @property
    def package_root(self) -> Path:
        return Path(__file__).resolve().parent.parent

    @property
    def templates_dir(self) -> Path:
        return self.package_root / "templates"

    def ensure_dirs(self) -> None:
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.repos_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.org_templates_dir.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
