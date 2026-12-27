"""Fix #643: kurulu bir paket `pkg_resources` istiyor ama ortamda yok -> onu tasiyan son setuptools serisi kurulur.

Kanit (bitmakerla/estela d3c9b48): `drf_yasg/__init__.py`, line 2 -> `ModuleNotFoundError: No module named 'pkg_resources'`.
Python 3.12+ ve uv ortamlari setuptools icermez; yeni setuptools surumleri de `pkg_resources`'i artik tasimaz. Paketler bu
bagimliligi bildirmedigi icin gereksinim dosyasinda gorunmez.
Yalniz ust duzey `__init__.py` ve tek dosyali moduller okunur; `try` icindeki (girintili) import istege bagli sayilir.
Fix #666: resmi Python imajindaki kurulumda ayni denetim kabuk adimi olarak calisir (exa-studio/ApiVault 95366e3.log:3393,
`rest_framework_simplejwt/__init__.py`; gunicorn setuptools 84'u getirmisti, o surumde modul yok).
Fix #765: ayni iki noktada eski six de denetlenir. six 1.16'dan onceki `six.moves` ice aktaricisinda `find_spec` yok; Python
3.12 `find_module`e dusmeyi kaldirdi (ApiVault `six==1.14.0`: `ModuleNotFoundError: No module named 'six.moves'`).
"""
import re
from pathlib import Path
from typing import Optional

REQUIREMENT = "setuptools<81"
SIX_REQUIREMENT = "six>=1.16"
_VENV_VERSION = re.compile(r"^version(?:_info)?\s*=\s*3\.(\d+)", re.MULTILINE)
_IMPORT = re.compile(r"^(?:import pkg_resources\b|from pkg_resources\b[\w.]* import )", re.MULTILINE)
_OWN = {"setuptools", "pkg_resources", "pip", "_distutils_hack"}


def container_step(lib: str = "/usr/local/lib") -> str:
    """Kapsayicida `pip install`dan sonra calisan adim: modul varsa ya da isteyen yoksa hicbir sey yapmaz, kosuyu hic durdurmaz.
    Komut `sh -c "..."` icinde tasinir; cift tirnak icermez."""
    own = "|".join(sorted(_OWN))
    return (f"(for d in {lib}/python3*/site-packages; do [ -d $d/pkg_resources ] || "
            f"! grep -lwE '^(import|from) pkg_resources' $d/*.py $d/*/__init__.py 2>/dev/null | grep -qvE '/({own})/' || "
            f"(echo 'Kurulu bir paket pkg_resources istiyor, modul yok (Fix #666): {REQUIREMENT} kuruluyor'; "
            f"pip install '{REQUIREMENT}') || echo 'UYARI: {REQUIREMENT} kurulamadi'; done; "
            f"for d in {lib}/python3.1[2-9]/site-packages; do [ ! -f $d/six.py ] || grep -q 'def find_spec' $d/six.py || "
            f"(echo 'Kurulu six bu Python ile calismiyor (Fix #765): {SIX_REQUIREMENT} kuruluyor'; "
            f"pip install '{SIX_REQUIREMENT}') || echo 'UYARI: {SIX_REQUIREMENT} kurulamadi'; done; true)")


def site_packages(python_bin: Path) -> Optional[Path]:
    root = python_bin.parent.parent
    found = [root / "Lib" / "site-packages", *sorted(root.glob("lib/python3*/site-packages"))]
    return next((d for d in found if d.is_dir()), None)


def six_is_broken(python_bin: Path) -> bool:
    """Fix #765: Python 3.12+ sanal ortaminda `find_spec`siz six var mi; surum okunamazsa False."""
    folder = site_packages(python_bin)
    try:
        version = _VENV_VERSION.search((python_bin.parent.parent / "pyvenv.cfg").read_text(encoding="utf-8", errors="ignore"))
        return bool(folder and version and int(version.group(1)) >= 12
                    and "def find_spec" not in (folder / "six.py").read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        return False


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
