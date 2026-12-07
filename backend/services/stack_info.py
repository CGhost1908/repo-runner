"""Detector sonucu ve dosya yardimcilari: mixin modulleri dongusel import olmadan kullanir."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List

@dataclass
class StackInfo:
    framework: str
    is_standard: bool
    install_command: Optional[str]
    run_command: Optional[str]
    has_dockerfile: bool
    entrypoint: Optional[str] = None
    detected_files: List[str] = field(default_factory=list)
    services: List[dict] = field(default_factory=list)
    env_vars: List[dict] = field(default_factory=list)
    ai_requirements: Optional[dict] = None

PY_SERVICE_DIRS = (".", "backend", "server", "api", "app", "src", "service")
PY_PROJECT_FILES = ("pyproject.toml", "setup.py", "Pipfile")


def read_text_any(path: Path) -> str:
    """Text with BOM sniffing: Windows `pip freeze > requirements.txt` in PowerShell writes UTF-16."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8-sig", errors="ignore")


def find_requirements(d: Path) -> Optional[str]:
    """requirements file name in d: exact, a typo of it (reqiurements.txt), or requirements/<base|prod>.txt."""
    import difflib
    if (d / "requirements.txt").exists():
        return "requirements.txt"
    txts = [f.name for f in d.glob("*.txt")] if d.is_dir() else []
    close = difflib.get_close_matches("requirements.txt", txts, n=1, cutoff=0.8)
    if close:
        return close[0]
    for name in ("base.txt", "prod.txt", "production.txt", "common.txt"):
        if (d / "requirements" / name).exists():
            return f"requirements/{name}"
    return None


def find_python_service_dir(repo_dir: Path) -> Optional[str]:
    for sub in PY_SERVICE_DIRS:
        d = repo_dir / sub
        if d.is_dir() and (find_requirements(d) or any((d / f).exists() for f in PY_PROJECT_FILES)):
            return sub
    return None
