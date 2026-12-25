"""Fix #771: Laravel arayuzu (`@vite`) sunucudan once, PHP ile ayni kapsayicida derlenir.

Imza: RetroAchievements/RAWeb (555d809): goc ve sunucu tamam, her istek 500: `Vite manifest not found at:
/app/public/assets/build/DEV/manifest.json`. Uretilen komutta arayuz derlemesi yoktu.
Neden ayni kapsayici: `prebuild` betigi `php artisan ziggy:generate` cagirir; Node ayri kapsayicida olsa PHP'yi bulamaz.
Neden sunucudan once: manifest yokken sunucu 500 verir, saglik izlemesi de bunu basarisizlik sayardi. Beklerken derleme satirlari
ilerleme sayilir (#692). Sure sinirlidir; dusen ya da uzayan derleme yalniz uyarir, sunucu yine baslar. Tohumdan (#744) once
gelir ki arka plandaki tohum derlemeyi yavaslatmasin.
APP_URL bu kosunun adresidir: Vite `base` ve ziggy adresi oradan okuyup dosyalara gomer (RAWeb ornegi: localhost:64000).
Uretilen manifest bu yuzden yeniden kullanilmaz; yalniz depoya islenmis manifest derlemeyi atlatir.
"""
import json
import subprocess
from pathlib import Path

from backend.services import node_pm
from backend.services.stack_info import iter_repo_files, read_text_any

NOTE = "Fix #771: arayüz `@vite` kullanıyor ve derlenmiş manifest depoda yok; sunucudan önce aynı konteynerde derlenir"
BUDGET_S = 420  # Node + paket kurulumu + derleme; composer ve gocle birlikte saglik beklemesinin ust sinirina sigmali
DEFAULT_NODE = 24
_N = "https://raw.githubusercontent.com/tj/n/v10.2.0/bin/n"
_SERVE = "php artisan serve "
_SEED = "(case ${DB_HOST:-"  # laravel_seed.step'in basi


def _committed_manifest(repo_dir: Path) -> bool:
    public = repo_dir / "public"
    if not public.is_dir():
        return False
    try:
        listed = subprocess.run(["git", "-C", str(repo_dir), "ls-files", "--", "public"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        listed = None
    if listed is not None and listed.returncode == 0:
        files = [repo_dir / line for line in listed.stdout.splitlines() if line.endswith("manifest.json")]
    else:  # git'siz klasor: kaynagi ayirt edilemez, diskteki manifest yeterli sayilir
        files = list(public.glob("**/manifest.json"))
    return any(f.is_file() and '"isEntry"' in read_text_any(f) for f in files)


def needed(repo_dir: Path) -> bool:
    try:
        package = json.loads(read_text_any(repo_dir / "package.json"))
        plugin = any("laravel-vite-plugin" in (package.get(k) or {}) for k in ("dependencies", "devDependencies"))
        build = (package.get("scripts") or {}).get("build")
    except (OSError, ValueError, AttributeError, TypeError):
        return False
    views = repo_dir / "resources" / "views"
    if not plugin or not build or not views.is_dir():
        return False
    uses = any("@vite" in text or "Vite::" in text for text in map(read_text_any, iter_repo_files(views, (".php",))))
    return uses and not _committed_manifest(repo_dir)


def _package_steps(repo_dir: Path, major: int) -> str:
    manager = node_pm.detect_package_manager(repo_dir)
    if manager == "pnpm":
        pin = node_pm.pnpm_engine_pin(repo_dir) if major >= 16 else ""
        prepare = node_pm._pnpm_prep(major) + (f"corepack prepare pnpm@{pin} --activate && " if pin else "")
        # Onaysiz derleme betikleri kurulumu dusurmesin (#161); `pnpm run` da ayni denetimi yaptigi icin ortamdan verilir
        return ("export npm_config_strict_dep_builds=false pnpm_config_strict_dep_builds=false && "
                f"{prepare}pnpm install && pnpm run build")
    if manager in ("yarn", "bun"):
        return f"npm install -g {manager} && {manager} install && {manager} run build"
    return f"{'npm ci' if (repo_dir / 'package-lock.json').is_file() else 'npm install'} && npm run build"


def step(repo_dir: Path, port: int) -> str:
    """Kabuk adimi. Ic betikte tirnak yok: tek tirnak icinde, o da sh -c "..." icinde durur."""
    major = node_pm.declared_node_major(repo_dir) or DEFAULT_NODE
    # composer:2 Alpine'dir (musl): nodejs.org ikilisi orada calismaz
    node = (f"if command -v apk; then apk add --no-cache nodejs npm; else curl -fsSL -o /usr/local/bin/n {_N} && "
            f"chmod +x /usr/local/bin/n && n {major}; fi")
    script = (f"export APP_URL=http://localhost:{port} COREPACK_ENABLE_DOWNLOAD_PROMPT=0 && {node} && "
              f"{_package_steps(repo_dir, major)}")
    return (f"(timeout {BUDGET_S} sh -c '{script}' || "
            f"echo 'UYARI: arayuz derlemesi basarisiz ya da {BUDGET_S} sn icinde bitmedi, sunucu yine de baslatiliyor')")


def with_build(repo_dir: Path, run: str, port: int) -> str:
    """Kapsayici komutuna derlemeyi ekler: tohumdan, yoksa sunucudan hemen once. Gerekmiyorsa komut aynen doner."""
    at = run.find(_SEED) if _SEED in run else run.rfind(_SERVE)
    if at < 0 or not needed(repo_dir):
        return run
    return f"{run[:at]}{step(repo_dir, port)} && {run[at:]}"
