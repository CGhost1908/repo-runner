"""Google App Engine'e bagli platformlar (oppia): SDK + dev_appserver ister, otomatik baslatilamaz."""
import re
from pathlib import Path
from typing import Optional

MAX_PY_FILES = 300
MAX_FILE_BYTES = 200_000
SKIP_DIRS = {"node_modules", ".git", "venv", ".venv", "env", "__pycache__", "site-packages"}
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+google\.appengine\b", re.M)
YAML_RE = re.compile(r"^\s*(runtime\s*:\s*python27\b|api_version\s*:|threadsafe\s*:)", re.M)


def _read(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            return fh.read(MAX_FILE_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return ""


def _py_files(repo_dir: Path):
    count = 0
    for sub in ("", "core", "src"):
        base = repo_dir / sub if sub else repo_dir
        if not base.is_dir():
            continue
        pattern = base.glob("*.py") if not sub else base.rglob("*.py")
        for f in pattern:
            if any(p in SKIP_DIRS for p in f.relative_to(repo_dir).parts):
                continue
            count += 1
            if count > MAX_PY_FILES:
                return
            yield f


def gae_signal(repo_dir: Path) -> Optional[str]:
    """Neden GAE platformu oldugunu soyleyen kisa aciklama; sinyal yoksa None. Tek basina app.yaml yetmez."""
    for name in ("app.yaml", "app_dev.yaml"):
        f = repo_dir / name
        if f.is_file() and YAML_RE.search(_read(f)):
            return f"{name} declares a Python 2.7 / legacy GAE runtime"
    for f in _py_files(repo_dir):
        if IMPORT_RE.search(_read(f)):
            return f"{f.relative_to(repo_dir).as_posix()} imports google.appengine"
    cands = [repo_dir / n for n in ("README.md", "README.rst", "README", "package.json", "Makefile")]
    scripts = repo_dir / "scripts"
    if scripts.is_dir():
        cands += sorted(scripts.glob("*.py"))[:50]
    for f in cands:
        if f.is_file() and "dev_appserver" in _read(f):
            return f"{f.relative_to(repo_dir).as_posix()} mentions dev_appserver"
    return None
