"""Fix #762: kapsayicida derleme ciktisi Windows baglama noktasi yerine adli Docker biriminde durur.

Olcum (#760, ayni npm kurulumu): baglama noktasi 165/181 sn, birim 23/24 sn. Rust `target/` ayni klasore binlerce kucuk dosya
yazar (AsterYggdrasil 2700 sn'de bitmedi). Hiz kazanci Rust'ta ayrica olculmedi.
Neden anonim degil: `--rm` anonim birimi siler; bellek yetersizligi (#578), eksik ortam (#441), yan servis gibi yeniden denemeler
derlenmis paketlerin kalmasina dayanir. Ad, klasorun tam yolundan turer: ayni depoda sabit, depolar arasinda ayri.
Omur: durdurma istegi, hicbir kapsayicinin kullanmadigi `rr_cache_` birimlerini siler; yarida kalan kosununki de boylece toplanir.
"""
import hashlib
import logging
import re
import subprocess
from pathlib import Path
from typing import Collection

logger = logging.getLogger(__name__)

PREFIX = "rr_cache_"
_NAME = re.compile(rf"\b{PREFIX}[a-z0-9_]+")
_INSIDE_APP = re.compile(r"^(?:[A-Za-z0-9_.-]+:)?/app/[^:]+$")


def named(repo_dir: Path, rel: str) -> str:
    """`docker run -v` degeri: /app/<rel> icin bu depoya ozgu adli birim."""
    root = hashlib.sha256(repo_dir.resolve().as_posix().lower().encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^a-z0-9]+", "_", rel.lower()).strip("_")[:40]
    return f"{PREFIX}{root}_{slug}:/app/{rel}"


def cargo_target(repo_dir: Path) -> tuple:
    """`target/` yoksa, bossa ya da cargo'nun kendi ciktisiysa (CACHEDIR.TAG) birim; kaynak klasoruyse ()."""
    target = repo_dir / "target"
    try:
        if target.exists() and not (target / "CACHEDIR.TAG").is_file() and (not target.is_dir() or any(target.iterdir())):
            return ()
    except OSError:
        return ()
    return (named(repo_dir, "target"),)


def without_app_volumes(cmd: list[str]) -> list[str]:
    """/app icine baglanan birimler olmadan ayni komut: konteynerde `git clone ... /app` bos klasor ister (Fix #530/#539)."""
    out, skip = [], False
    for i, arg in enumerate(cmd):
        if skip:
            skip = False
        elif arg == "-v" and i + 1 < len(cmd) and _INSIDE_APP.match(cmd[i + 1]):
            skip = True
        else:
            out.append(arg)
    return out


def _docker(args: list[str]) -> str:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=40, check=False).stdout or ""
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("derleme birimi temizligi: docker %s basarisiz: %s", args[0], exc)
        return ""


def names_in(cmd: list[str]) -> set[str]:
    return {name for arg in cmd for name in _NAME.findall(arg)}


def discard(keep: Collection[str]) -> None:
    """Kullanilmayan `rr_cache_` birimlerini siler; suren kosularin (iki deneme arasinda bos gorunebilir) birimleri kalir."""
    listed = _docker(["volume", "ls", "-q", "--filter", "dangling=true", "--filter", f"name={PREFIX}"]).split()
    unused = [name for name in listed if name.startswith(PREFIX) and name not in keep]
    if unused:
        _docker(["volume", "rm", *unused])
