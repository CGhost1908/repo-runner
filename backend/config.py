from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_workspace(home: Path) -> Path:
    """Fix #896: yolunda noktayla baslayan klasor varsa Express 5 `res.sendFile(<mutlak yol>)` dosyayi gizli sayip 404 doner
    (h4harsimran/streambridge: `.repo-runner/...`). Icinde proje olan eski klasor tasinmaz, kullanilmaya devam eder."""
    legacy = home / ".repo-runner" / "workspaces"
    if legacy.is_dir() and any(legacy.iterdir()):
        return legacy
    return home / "repo-runner-workspaces"


class Settings(BaseSettings):
    workspace_dir: Path = Field(default_factory=lambda: default_workspace(Path.home()))
    default_backend_port: int = 7001
    default_frontend_port: int = 7000
    port_pool: list[int] = [7001, 7000, 7002, 7003]

    model_config = SettingsConfigDict(env_prefix="REPO_RUNNER_")

def get_settings() -> Settings:
    settings = Settings()
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    return settings
