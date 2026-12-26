"""Fix #489: README'nin yazdigi `cp .env.example apps/api/.env` kopyasi yapilir.

Imza (palavido-dev/gratis-gis): kokteki `.env.example` README'de iki alt pakete kopyalaniyor; urun yalniz kok `.env`i
olusturuyordu, portal-api `DATABASE_URL must be set before PrismaService can construct its adapter` ile dusuyordu (turbo kok
ortamini alt gorevlere aktarmaz). Yalniz satirin tamami `cp <sablon> <hedef>` ise, sablon depoda varsa, hedefin adi `.env*`
ise, klasoru depo icinde varsa ve hedef yoksa uygulanir. Var olan dosyaya dokunulmaz, deger uydurulmaz, kabuk calistirilmaz.

Fix #625 (opendatacube/datacube-ows 4c206d0): README.rst `cp .env_simple .env # for a single ows config file setup` diyor;
`.env_simple` bilinen sablon adlarindan degil ve hedef kok `.env` oldugu icin atlaniyordu, DATACUBE_OWS_CFG bos kaldi.
Kok `.env` de hedef olabilir; sablon adi `.env` ile baslayan ya da `.env` ile biten herhangi bir dosyadir (yayin ortami
dosyasi haric). Bilinen adlar once kopyalanir (routes._sync_env_vars_to_files), bu yuzden onlarin sirasi degismez.
"""
import os
import re
from pathlib import Path
from typing import Callable, Optional

from backend.services import env_placeholders, local_secret, path_guard

_DOCS = ("README.md", "readme.md", "Readme.md", "README.rst", "CONTRIBUTING.md", "SETUP.md", "docs/SETUP.md")
_CP = re.compile(r"^[ \t]*(?:\$[ \t]+)?cp[ \t]+(?:-n[ \t]+)?([\w./-]+)[ \t]+([\w./-]+)[ \t]*(?:#.*)?$", re.M)
_TEMPLATE = re.compile(r"(?:^|\.)env\.|^\.env[_-]\w|^[\w-]+\.env$")
_PRODUCTION = re.compile(r"(?:^|[._-])prod(?:uction)?(?:[._-]|$)", re.IGNORECASE)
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
                    or not re.match(r"\.env(?:\.[\w-]+)*$", target.name)
                    or target.parent == repo_dir and (target.name != ".env" or _PRODUCTION.search(source.name))):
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
            data = source.read_bytes()
            if target.parent == repo_dir:  # kok `.env`: #521/#522 yer tutucu kurali burada da gecerli
                text = env_placeholders.neutralize(data.decode("utf-8", errors="ignore"))[0]
                data = local_secret.lengthen_samples(text, repo_dir)[0].encode("utf-8")  # Fix #843
            with open(target, "xb") as fh:
                fh.write(data)
        except OSError:
            continue
        created.append(target)
        if log_cb:
            log_cb(f"[ENV] Fix #489: {target.relative_to(repo_dir).as_posix()} README'deki gibi "
                   f"{source.relative_to(repo_dir).as_posix()} dosyasından kopyalandı")
    return created
