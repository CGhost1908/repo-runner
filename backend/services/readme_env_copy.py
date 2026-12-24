"""Fix #489: README'nin yazdigi `cp .env.example apps/api/.env` kopyasi yapilir.

Imza (palavido-dev/gratis-gis): kokteki `.env.example` README'de iki alt pakete kopyalaniyor; urun yalniz kok `.env`i
olusturuyordu, portal-api `DATABASE_URL must be set before PrismaService can construct its adapter` ile dusuyordu (turbo kok
ortamini alt gorevlere aktarmaz). Yalniz satirin tamami `cp <sablon> <hedef>` ise, sablon depoda varsa, hedefin adi `.env*`
ise, klasoru depo icinde varsa ve hedef yoksa uygulanir. Var olan dosyaya dokunulmaz, deger uydurulmaz, kabuk calistirilmaz.
"""
import os
import re
from pathlib import Path
from typing import Callable, Optional

from backend.services import path_guard

_DOCS = ("README.md", "readme.md", "Readme.md", "README.rst", "CONTRIBUTING.md", "SETUP.md", "docs/SETUP.md")
_CP = re.compile(r"^[ \t]*(?:\$[ \t]+)?cp[ \t]+(?:-n[ \t]+)?([\w./-]+)[ \t]+([\w./-]+)[ \t]*(?:#.*)?$", re.M)
_TEMPLATE = re.compile(r"(?:^|\.)env\.|^(?:template|example|sample)\.env$")
MAX_BYTES = 256 * 1024


def documented_copies(repo_dir: Path) -> list[tuple[Path, Path]]:
    """(sablon, hedef) ciftleri: README sirasiyla, her hedef bir kez."""
    out: dict[Path, Path] = {}
    for name in _DOCS:
        doc = repo_dir / name
        try:
            text = doc.read_text(encoding="utf-8", errors="ignore") if doc.is_file() else ""
        except OSError:
            continue
        for src, dst in _CP.findall(text):
            source, target = repo_dir / src, repo_dir / dst
            if (".." in src.split("/") or ".." in dst.split("/") or not _TEMPLATE.search(source.name)
                    or not re.match(r"\.env(?:\.[\w-]+)*$", target.name) or target.parent == repo_dir):
                continue
            if (source.is_file() and not source.is_symlink() and target.parent.is_dir() and not os.path.lexists(target)
                    and path_guard.is_inside(repo_dir, source) and path_guard.is_inside(repo_dir, target.parent)):
                out.setdefault(target, source)
    return [(s, t) for t, s in out.items()]


def provision_documented_env_copies(repo_dir: Path, log_cb: Optional[Callable[[str], None]] = None) -> list[Path]:
    created: list[Path] = []
    for source, target in documented_copies(repo_dir):
        try:
            if source.stat().st_size > MAX_BYTES:
                continue
            with open(target, "xb") as fh:
                fh.write(source.read_bytes())
        except OSError:
            continue
        created.append(target)
        if log_cb:
            log_cb(f"[ENV] Fix #489: {target.relative_to(repo_dir).as_posix()} README'deki gibi "
                   f"{source.relative_to(repo_dir).as_posix()} dosyasından kopyalandı")
    return created
