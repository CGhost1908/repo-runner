from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_workspace(home: Path) -> Path:
    """Fix #897 (#896'nin devami): yeni klonlar HER ZAMAN noktasiz koke yazilir. Express 5 `res.sendFile(<mutlak yol>)`
    yolun herhangi bir parcasi noktayla basliyorsa dosyayi gizli sayip 404 doner (h4harsimran/streambridge: `.repo-runner/...`).
    #896 dolu eski klasoru varsayilan yapiyordu; mevcut kullanicinin yeni klonlari da noktali koke gidiyordu."""
    return home / "repo-runner-workspaces"


def legacy_workspace(home: Path) -> Path:
    """Eski kok: tasinmaz, silinmez; yalniz kayitli projeleri bulmak/acmak icin ikincil arama yolu."""
    return home / ".repo-runner" / "workspaces"


class Settings(BaseSettings):
    workspace_dir: Path = Field(default_factory=lambda: default_workspace(Path.home()))
    legacy_workspace_dir: Path = Field(default_factory=lambda: legacy_workspace(Path.home()))
    default_backend_port: int = 7001
    default_frontend_port: int = 7000
    port_pool: list[int] = [7001, 7000, 7002, 7003]

    model_config = SettingsConfigDict(env_prefix="REPO_RUNNER_")

    @property
    def workspace_roots(self) -> list[Path]:
        """Kayitli projelerin aranacagi kokler. Yazma yalniz workspace_dir'e. Eski kok yalniz varsayilan kok kullanilirken
        (kullanici baska kok secmediyse) ve varsa eklenir: ozel kok secen, eski projeleri istiyorsa kokunu eski yola ayarlar."""
        roots = [self.workspace_dir]
        old = self.legacy_workspace_dir
        if old != self.workspace_dir and old.is_dir() and self.workspace_dir == default_workspace(old.parent.parent):
            roots.append(old)
        return roots


def get_settings() -> Settings:
    settings = Settings()
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    return settings
