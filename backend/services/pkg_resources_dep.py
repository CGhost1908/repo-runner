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


# Fix #674: kapsayicida `pip install -r` sonrasi kurulu paketler okunamaz (komut kosmadan once uretilir); #643'un yerel sinyali
# (kurulu paket `pkg_resources` istiyor) yerine gereksinim dosyasindaki ADLAR kullanilir. Yalniz gunlukle kanitlanmis, bagimliligi
# bildirmeyen paketler: drf-yasg (`drf_yasg/__init__.py` line 2, estela d3c9b48) ve djangorestframework-simplejwt
# (`rest_framework_simplejwt/__init__.py` line 1, exa-studio/ApiVault 95366e3.log:3393-3394, python:3.12 imaji).
UNDECLARED_USERS = frozenset({"drf-yasg", "djangorestframework-simplejwt"})
_COMMAND = re.compile(r"(pip3?|python3? -m pip) install -r ([\w./-]+)(?: [A-Za-z0-9][\w.-]*)*")
_NAME = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")


def container_install(install: Optional[str], original: Optional[str], folder: Path) -> Optional[str]:
    """`install` kapsayici kurulum komutu, `original` degismemis hali. Gereksinim dosyasi UNDECLARED_USERS'tan birini
    istiyorsa komutun sonuna uyumlu setuptools eklenir; dosya yoksa/okunmuyorsa/sinyal yoksa `install` aynen doner."""
    m = _COMMAND.fullmatch(original or "")
    if not install or m is None:
        return install
    path = (folder / m.group(2)).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        return install
    from backend.services.stack_info import read_text_any
    names = set()
    for raw in read_text_any(path).splitlines():
        found = _NAME.match(raw.strip())
        if found and not raw.lstrip().startswith(("-", "#")):
            names.add(re.sub(r"[-_.]+", "-", found.group(1)).lower())
    if not names & UNDECLARED_USERS:
        return install
    return f"{install} && {m.group(1)} install -q '{REQUIREMENT}'"
