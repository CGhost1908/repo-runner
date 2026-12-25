"""Fix #672: psycopg 3 kurulu ama calisan bir uygulamasi yok -> repo'nun kendi `psycopg[binary]` ekstrasi kurulur.

Kanit (TruePPM/trueppm 95366e3.log:446-509): `pip install .` yalniz zorunlu `psycopg>=3.1.8,<4.0` bagimliligini kurdu;
`psycopg[binary]` ayni pyproject'te istege bagli ekstrada (`binary = [...]`, pyproject.toml:223). Windows'ta libpq yok:
`ImportError: no pq wrapper available` -> Django `psycopg2`'ye duser -> `ModuleNotFoundError: No module named 'psycopg2'`.

Kural (hepsi birden): ortamda `psycopg` (3) var; `psycopg_binary` ve `psycopg_c` yok; sistemde libpq bulunamiyor; deponun
pyproject.toml'u (optional-dependencies / dependency-groups) `psycopg[binary]` ya da `psycopg[c]` gereksinimini KENDISI bildiriyor.
Davranis: depodaki o gereksinim metni aynen bir kez kurulur (surum araligi repoya aittir). Sinyal yoksa hicbir sey kurulmaz.
"""
import ctypes.util
import re
import tomllib
from pathlib import Path
from typing import Optional

from backend.services.pkg_resources_dep import site_packages

_IMPLEMENTATIONS = ("psycopg_binary", "psycopg_c")
_EXTRAS = ("binary", "c")
_PLAIN = re.compile(r"^psycopg\[(binary|c)\]\s*[<>=!~,.\w*]*$")  # yalniz surum araligi; URL / dosya yolu kurulmaz


def _declared(repo_dir: Path) -> list[str]:
    try:
        data = tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return []
    groups = [*(data.get("project", {}).get("optional-dependencies") or {}).values(),
              *(data.get("dependency-groups") or {}).values()]
    return [item for group in groups if isinstance(group, list) for item in group if isinstance(item, str)]


def missing_implementation(repo_dir: Path, python_bin: Path) -> Optional[str]:
    """Deponun bildirdigi `psycopg[binary]`/`psycopg[c]` gereksinimi; kurulum gerekmiyorsa None."""
    folder = site_packages(python_bin)
    if folder is None or not (folder / "psycopg").is_dir() or any((folder / n).is_dir() for n in _IMPLEMENTATIONS):
        return None
    if ctypes.util.find_library("pq"):
        return None
    wanted = {}
    for item in _declared(repo_dir):
        text = item.split(";")[0].strip()
        if m := _PLAIN.match(text):
            wanted.setdefault(m.group(1), text)
    return next((wanted[e] for e in _EXTRAS if e in wanted), None)
