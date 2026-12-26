"""Fix #548: Composer paketinin calistirilabilir gelistirme uygulamasi (Orchestra Testbench workbench).

Laravel paketlerinde artisan/public yoktur; paketi tarayicida gosteren uygulama `composer serve` betigindeki
`testbench serve`'dur (durable-workflow/waterline, capell-app/capell). `php -S` o depolarda 404'ten baska sey vermez.
"""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

# Uygulama degil, baska uygulamaya kurulan paket turleri (getcomposer.org/doc/04-schema.md#type + catilarin turleri)
PACKAGE_TYPES = frozenset({"library", "metapackage", "composer-plugin", "symfony-bundle", "laravel-package"})
_WEB_DIRS = ("", "public", "public_html", "web", "www", "htdocs", "html", "webroot", "pub", "app", "demo", "example",
             "examples", "src", "site")
_URL_KEYS = ("APP_URL", "ASSET_URL")


def composer(repo_dir: Path) -> dict:
    try:
        data = json.loads(read_text_any(repo_dir / "composer.json"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def workbench_run(repo_dir: Path, port: int) -> Optional[str]:
    """`composer serve` testbench'i baslatiyorsa ayni komut, bizim adres ve portumuzla; degilse None."""
    config = repo_dir / "testbench.yaml"
    scripts = composer(repo_dir).get("scripts")
    if not config.is_file() or not isinstance(scripts, dict):
        return None
    steps = scripts.get("serve")
    steps = steps if isinstance(steps, list) else [steps]
    if not any(re.search(r"\btestbench\s+serve\b", str(s)) for s in steps):
        return None
    text = read_text_any(config)  # testbench.yaml'daki sabit adres sayfanin varliklarini baska porta yollar
    urls = "".join(f"{k}=http://localhost:{port} " for k in _URL_KEYS if re.search(rf"^\s+{k}\s*:", text, re.M))
    build = "composer run --no-interaction build && " if "@build" in steps and "build" in scripts else ""
    return f"{build}{_schema_prepare(text, scripts)}{urls}php vendor/bin/testbench serve --host=0.0.0.0 --port={port}"


_DECLARED_MIGRATIONS = re.compile(r"^migrations\s*:", re.M)
_SCHEMA_STEP = re.compile(r"create-sqlite-db|\bmigrate\b|db:seed", re.I)
_NON_SQLITE = re.compile(r"^\s+DB_CONNECTION\s*:\s*['\"]?(?!sqlite\b)\w", re.M)


def _schema_prepare(config_text: str, scripts: dict) -> str:
    """Fix #827 (capell-app/capell): `testbench.yaml` gobegi `migrations:` ile gobek yollarini bildiriyor ama `workbench:build`
    ne sqlite dosyasini kuruyor ne goc kosuyor; Testbench'in varsayilan sqlite'i yok, `Schema::hasTable` istisna atiyor
    (`RuntimeSchemaState::probeTable` -> SchemaProbeFailedException) ve her istek HTTP 500. Sunucudan once bir kez atilabilir
    sqlite dosyasi + `migrate --force` (`migrate:fresh` yok: yeniden denemede veriyi silmez). Depo kendi build/serve
    betiginde ya da testbench.yaml'da sqlite/goc adimi veriyorsa, ya da env baska surucu seciyorsa bos doner."""
    if not _DECLARED_MIGRATIONS.search(config_text) or _NON_SQLITE.search(config_text):
        return ""
    if _SCHEMA_STEP.search(config_text) or _SCHEMA_STEP.search(str(scripts.get("build", ""))):
        return ""
    warn = "UYARI: {} basarisiz, sunucu yine de baslatiliyor"
    return (f"(php vendor/bin/testbench workbench:create-sqlite-db || echo '{warn.format('sqlite dosyasi')}') && "
            f"(php vendor/bin/testbench migrate --force || echo '{warn.format('migrate')}') && ")


def is_declared_package(repo_dir: Path) -> bool:
    """`type` acikca paket turu ve depoda acilacak sayfa yok (index.php/html hicbir bilinen web klasorunde degil)."""
    if str(composer(repo_dir).get("type") or "").lower() not in PACKAGE_TYPES:
        return False
    return not any((repo_dir / d / f"index.{ext}").is_file() for d in _WEB_DIRS for ext in ("php", "html", "htm"))
