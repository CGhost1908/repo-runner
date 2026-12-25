"""Fix #690: Go modulunun ic paketi modulun disinda duruyorsa, deponun kendi `cp -r` adimi derlemeden once uygulanir.

euanwm/OpenWeightlifting: `backend` modulu `backend/event_data` paketini ister, klasor depo kokundedir; Makefile
(`cp -r event_data/ backend/event_data/`) ve GitHub Actions derlemeden once kopyalar. Kopyasiz: `package backend/event_data
is not in std`. Kural yalniz uc kanit birlikteyse calisir: (1) calisacak main paketi modulun kendi yolundaki bir paketi ister
ve klasoru yoktur, (2) Makefile ya da .github/workflows icinde degiskensiz bir `cp -r KAYNAK HEDEF` yazar, (3) bu kopya tam o
paketi (.go dosyalariyla) olusturur. Kaynak ve hedef depo icindedir, baglanti izlenmez, var olan klasorun ustune yazilmaz.
Komut calistirilmaz; kopyayi Python yapar.
"""
import os
import re
import shutil
from pathlib import Path
from typing import Callable, Iterator, Optional

from backend.services.stack_info import read_text_any

MAX_BYTES = 1_000_000_000
_MAKEFILES = ("Makefile", "makefile", "GNUmakefile")
_COPY = re.compile(r"(?:^|&&|;|\brun:)\s*[@-]*cp\s+-[a-zA-Z]*[rRa][a-zA-Z]*\s+([\w./-]+)\s+([\w./-]+)\s*(?=$|&&|;|#)", re.M)


def _recipes(root: Path, module: Path) -> Iterator[tuple[Path, str]]:
    """(komutun calistigi klasor, dosya metni)."""
    for base in dict.fromkeys((root, module)):
        if found := next((base / n for n in _MAKEFILES if (base / n).is_file()), None):
            yield base, read_text_any(found)
    flows = root / ".github" / "workflows"
    for path in sorted(flows.glob("*.y*ml")) if flows.is_dir() else ():
        yield root, read_text_any(path)


def _written_copies(root: Path, module: Path) -> Iterator[tuple[Path, Path]]:
    """Yazili kopyalarin (kaynak klasor, olusacak klasor) ciftleri; `cp` gibi: hedef varsa icine, yoksa o adla."""
    for base, text in _recipes(root, module):
        for source, target in _COPY.findall(text):
            src, dst = (Path(os.path.normpath(base / p)) for p in (source, target))
            yield src, dst / src.name if dst.is_dir() else dst


def _inside(root: Path, path: Path) -> bool:
    return path != root and path.resolve().is_relative_to(root.resolve())


def _linked(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _size(folder: Path) -> int:
    total = 0
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not _linked(os.path.join(base, d))]
        total += sum(os.lstat(os.path.join(base, f)).st_size for f in files)
        if total > MAX_BYTES:
            break
    return total


def _source_of(root: Path, module: Path, package: Path) -> Optional[tuple[Path, Path]]:
    for src, dst in _written_copies(root, module):
        if (src.is_dir() and _inside(root, src) and _inside(root, dst) and not os.path.lexists(dst)
                and not dst.is_relative_to(src) and package.is_relative_to(dst)
                and any((src / package.relative_to(dst)).glob("*.go"))):
            return src, dst
    return None


def _copy(src: Path, dst: Path) -> None:
    """Yarim kalan kopya paket sanilmasin: once gecici ada, bitince asil ada."""
    partial = dst.with_name(f".{dst.name}.rr-partial")
    shutil.rmtree(partial, ignore_errors=True)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, partial, ignore=lambda base, names: [n for n in names if n == ".git" or _linked(os.path.join(base, n))])
        partial.rename(dst)
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def prepare(root: Path, module: Path, log: Callable[[str], None]) -> list[str]:
    """Kopyalanan paketlerin modul icindeki yollari; kural uymuyorsa []."""
    if not (module / "go.mod").is_file():
        return []
    from backend.services.go_embed import missing_packages
    done = []
    for rel in missing_packages(module):
        found = _source_of(root, module, module / rel)
        if not found:
            continue
        src, dst = found
        try:
            if _size(src) > MAX_BYTES:
                continue
            names = f"{src.relative_to(root).as_posix()} -> {dst.relative_to(root).as_posix()}"
            log(f"[RULE] Go modülü `{rel}` paketini istiyor, klasörü yok; deponun derleme adımındaki kopya yapılıyor (Fix #690): {names}")
            _copy(src, dst)
        except OSError as err:
            log(f"[WARN] `{rel}` paketi kopyalanamadı: {err}")
            continue
        done.append(rel)
    return done
