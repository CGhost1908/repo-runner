"""Fix #626: README'nin ana compose ile BIRLIKTE actigi ikinci compose dosyasindaki veritabani da yan servis olur.

Kanit (opendatacube/datacube-ows 4c206d0): `docker-compose.yaml` yalniz `ows` uygulamasini tanimliyor ve adresi `postgres`
olan bir veritabani bekliyor; `postgres` servisi `docker-compose.db.yaml` icinde. README.rst:
`docker compose -f docker-compose.yaml -f docker-compose.db.yaml up`. Ikinci dosya hic okunmadigi icin veritabani yoktu.
Yalniz ana dosya kokteki standart compose ise, icinde hic altyapi servisi yoksa ve README iki dosyayi ayni komutta aniyorsa
uygulanir; ikinci dosyadan yalniz altyapi servisleri alinir (ana dosyadaki ad ezilmez). test/ci/prod dosyasi alinmaz.
"""
import re
from pathlib import Path

import yaml

from backend.services import path_guard

_DOCS = ("README.md", "readme.md", "Readme.md", "README.rst", "CONTRIBUTING.md", "CONTRIBUTING.rst", "docs/README.md")
_COMMAND = re.compile(r"\bdocker[- ]compose((?:\s+(?:-f|--file)[ =]\S+){2,})")
_FILE = re.compile(r"(?:-f|--file)[ =](\S+)")
MAX_BYTES = 400_000


def documented_files(repo_dir: Path, main: Path) -> list[Path]:
    """README'de `main` ile ayni komutta gecen, kokteki oteki compose dosyalari (ilk gecen komut once)."""
    from backend.services.sidecars import _VARIANT_COMPOSE, _VARIANT_SKIP
    out: dict[Path, None] = {}
    for name in _DOCS:
        doc = repo_dir / name
        try:
            text = doc.read_text(encoding="utf-8", errors="ignore")[:MAX_BYTES] if doc.is_file() else ""
        except OSError:
            continue
        for options in _COMMAND.findall(text):
            files = [f.removeprefix("./") for f in _FILE.findall(options)]
            for extra in files if main.name in files else []:
                variant = _VARIANT_COMPOSE.match(extra)
                if variant and not _VARIANT_SKIP.search(variant.group(1).lower()) and (repo_dir / extra).is_file():
                    out.setdefault(repo_dir / extra)
    return [p for p in out if path_guard.is_inside(repo_dir, p)]


def infra_services(repo_dir: Path, main: Path, services: dict) -> dict:
    """Ana dosyada altyapi servisi yoksa belgelenen dosyalarin altyapi servisleri; aksi halde {}."""
    from backend.services.sidecars import COMPOSE_FILES, _image_base, _is_infra_image, service_image

    def infra(found) -> dict:
        return {n: s for n, s in found.items() if isinstance(s, dict) and (image := service_image(s, main.parent))
                and _is_infra_image(_image_base(image))} if isinstance(found, dict) else {}

    if main.parent != repo_dir or main.name not in COMPOSE_FILES or infra(services):
        return {}
    for path in documented_files(repo_dir, main):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore"))
        except (yaml.YAMLError, OSError):
            continue
        if extra := infra(data.get("services") if isinstance(data, dict) else None):
            return extra
    return {}
