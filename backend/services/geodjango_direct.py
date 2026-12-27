"""Fix #911: GeoDjango + ana makinede GDAL yok -> ana makine kurulumu atlanir, dogrudan #462 konteyner yolu.

Sinyal kaynak taramasiyla okunur (ag, surec, kurulum yok): Django settings'te `django.contrib.gis` ya da
`django.contrib.gis.db.backends.*` motoru. GDAL ana makinede yoksa `pip install` bos yere kosar, runserver GDAL hatasiyla
duser ve Fix #462 ayni kurulumu konteynerde ikinci kez kosturur.
"""
from __future__ import annotations

import ctypes.util
import glob
import os
import re
from pathlib import Path

LOG_LINE = "[RUNTIME] GeoDjango + ana makinede GDAL yok -> doğrudan kapsayıcı (#911)"
_GIS = re.compile(r"""['"]django\.contrib\.gis(?:\.db\.backends\.\w+)?['"]""")
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "site-packages", "__pycache__", "tests", "test", "docs"}
_MAX_BYTES, _MAX_FILES = 512_000, 400
_GDAL_NAMES = ("gdal", *(f"gdal{n}" for n in range(320, 299, -1)))


def _settings_file(path: Path) -> bool:
    return path.suffix == ".py" and (path.name.startswith("settings") or path.parent.name == "settings")


def uses_geodjango(repo_dir: Path) -> bool:
    """Settings dosyalarinda yorum disi `django.contrib.gis` var mi; sinirli, deterministik tarama."""
    seen = 0
    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(files):
            path = Path(root) / name
            if not _settings_file(path):
                continue
            seen += 1
            if seen > _MAX_FILES:
                return False
            try:
                if path.stat().st_size > _MAX_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(_GIS.search(line) for line in text.splitlines() if not line.lstrip().startswith("#")):
                return True
    return False


def host_has_gdal() -> bool:
    """GDAL_LIBRARY_PATH, bilinen kutuphane adlari ve PATH'teki gdal*.dll / libgdal.so* (kurulum ve ag yok)."""
    explicit = os.environ.get("GDAL_LIBRARY_PATH")
    if explicit and os.path.isfile(explicit):
        return True
    if any(ctypes.util.find_library(n) for n in _GDAL_NAMES):
        return True
    for folder in filter(None, os.environ.get("PATH", "").split(os.pathsep)):
        if glob.glob(os.path.join(folder, "gdal*.dll")) or glob.glob(os.path.join(folder, "libgdal.so*")):
            return True
    return False


def skip_host_attempt(repo_dir: Path) -> bool:
    """Ikisi birlikte: GeoDjango sinyali VAR ve ana makinede GDAL YOK."""
    return uses_geodjango(repo_dir) and not host_has_gdal()
