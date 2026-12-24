"""Fix #643: kurulu bir paket `pkg_resources` istiyor ama ortamda yok -> onu tasiyan son setuptools serisi kurulur.

Kanit (bitmakerla/estela d3c9b48): `drf_yasg/__init__.py`, line 2 -> `ModuleNotFoundError: No module named 'pkg_resources'`.
Python 3.12+ ve uv ortamlari setuptools icermez; yeni setuptools surumleri de `pkg_resources`'i artik tasimaz. Paketler bu
bagimliligi bildirmedigi icin gereksinim dosyasinda gorunmez.
Yalniz ust duzey `__init__.py` ve tek dosyali moduller okunur; `try` icindeki (girintili) import istege bagli sayilir.
"""
import re
from pathlib import Path
from typing import Optional

REQUIREMENT = "setuptools<81"
_IMPORT = re.compile(r"^(?:import pkg_resources\b|from pkg_resources\b[\w.]* import )", re.MULTILINE)
_OWN = {"setuptools", "pkg_resources", "pip", "_distutils_hack"}


def site_packages(python_bin: Path) -> Optional[Path]:
    root = python_bin.parent.parent
    found = [root / "Lib" / "site-packages", *sorted(root.glob("lib/python3*/site-packages"))]
    return next((d for d in found if d.is_dir()), None)


def user_of_missing_module(python_bin: Path) -> Optional[str]:
    """`pkg_resources`'i acilista isteyen kurulu paketin adi; modul zaten varsa ya da isteyen yoksa None."""
    folder = site_packages(python_bin)
    if folder is None or (folder / "pkg_resources").is_dir():
        return None
    for entry in sorted(folder.iterdir()):
        source = entry / "__init__.py" if entry.is_dir() else entry
        if entry.stem in _OWN or source.suffix != ".py" or not source.is_file():
            continue
        try:
            if _IMPORT.search(source.read_text(encoding="utf-8", errors="ignore")):
                return entry.stem
        except OSError:
            continue
    return None
