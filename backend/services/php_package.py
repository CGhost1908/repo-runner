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
    return f"{build}{urls}php vendor/bin/testbench serve --host=0.0.0.0 --port={port}"


def is_declared_package(repo_dir: Path) -> bool:
    """`type` acikca paket turu ve depoda acilacak sayfa yok (index.php/html hicbir bilinen web klasorunde degil)."""
    if str(composer(repo_dir).get("type") or "").lower() not in PACKAGE_TYPES:
        return False
    return not any((repo_dir / d / f"index.{ext}").is_file() for d in _WEB_DIRS for ext in ("php", "html", "htm"))
