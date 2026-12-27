"""Fix #469: `<betik> start` alt komutu yalniz betigin kaynaginda varsa uretilir.

dj-bolt/django-bolt: pyproject django + `django-bolt = "django_bolt.cli:main"`; README'de komut bulunamayinca Fix #76
`django-bolt start` uretiyordu ama cli.py yalniz `version` tanimliyor. Betigin modulu (ve ayni paketten ice aktardigi
moduller) depoda bulunup hicbirinde `start` yoksa False; modul bulunamazsa True (eski davranis).
"""
import ast
import re
import tomllib
from pathlib import Path

from backend.services.stack_info import read_text_any

_START = re.compile(r"\bdef\s+start\b|[\"']start[\"']")
_SOURCE_ROOTS = ("", "src", "python", "lib", "backend")
_MAX_MODULES = 40


def _target(repo_dir: Path, script: str) -> str:
    try:
        data = tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return ""
    for table in ((data.get("project") or {}).get("scripts"),
                  ((data.get("tool") or {}).get("poetry") or {}).get("scripts")):
        value = table.get(script) if isinstance(table, dict) else None
        if isinstance(value, str):
            return value.split(":", 1)[0].split("[", 1)[0].strip()
    return ""


def _module_file(repo_dir: Path, module: str):
    rel = Path(*module.split("."))
    for root in _SOURCE_ROOTS:
        for f in (repo_dir / root / rel.with_suffix(".py"), repo_dir / root / rel / "__init__.py"):
            if f.is_file():
                return f
    return None


def _imports(text: str, module: str, is_package: bool) -> list[str]:
    """Ayni ust paketten ice aktarilan modul adlari (goreli ice aktarma dahil)."""
    try:
        tree = ast.parse(text.lstrip("\ufeff"))
    except (SyntaxError, ValueError, RecursionError):
        return []
    top, out = module.split(".")[0], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = module.split(".")
                parts = parts[:len(parts) - node.level + (1 if is_package else 0)]
                base = ".".join([*parts, base] if base else parts)
            out += [base, *(f"{base}.{a.name}" for a in node.names)]
    return [m for m in out if m.split(".")[0] == top]


def has_start_command(repo_dir: Path, script: str) -> bool:
    module = _target(repo_dir, script)
    if not module or _module_file(repo_dir, module) is None:
        return True
    queue, seen = [module], set()
    while queue and len(seen) < _MAX_MODULES:
        name = queue.pop(0)
        path = None if name in seen else _module_file(repo_dir, name)
        seen.add(name)
        if path is None:
            continue
        try:
            text = read_text_any(path)
        except OSError:
            return True
        if _START.search(text):
            return True
        queue += [m for m in _imports(text, name, path.name == "__init__.py") if m not in seen]
    return bool(queue)  # sinir asildi: karar verilemez, eski davranis
