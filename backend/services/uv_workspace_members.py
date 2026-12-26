"""Fix #859: ornek projenin ice aktardigi uv calisma alani uyesi ana paketle birlikte kurulur.

Kanit (dj-bolt/django-bolt ef958e7): kok `pip install .` ile kuruldu, `python/example` ayarlari `bolt_mcp`i istiyor ve
`ModuleNotFoundError: No module named 'bolt_mcp'` ile dustu. Paket ayni depoda: `[tool.uv.workspace] members =
["python/bolt-mcp"]`. uv uyeyi kendisi baglar, pip baglamaz. Yalniz ornek kodunun adini andigi uye eklenir.
"""
import re
import tomllib
from pathlib import Path

from backend.services.stack_info import read_text_any

_SKIP = frozenset({"node_modules", ".venv", "venv"})
_SAFE_PATH = re.compile(r"[\w./-]+")


def _members(repo_dir: Path) -> list[Path]:
    try:
        data = tomllib.loads(read_text_any(repo_dir / "pyproject.toml"))
        patterns = data["tool"]["uv"]["workspace"]["members"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    root = repo_dir.resolve()
    found = [path for pattern in patterns if isinstance(pattern, str) and pattern and not Path(pattern).is_absolute()
             and ".." not in Path(pattern).parts for path in sorted(repo_dir.glob(pattern))]
    return [p for p in found if (p / "pyproject.toml").is_file() and p.resolve().is_relative_to(root) and p.resolve() != root]


def _import_names(member: Path) -> set[str]:
    return {init.parent.name for base in (member, member / "src") for init in base.glob("*/__init__.py")}


def with_used_members(repo_dir: Path, used_by: str, install_command: str) -> str:
    """`pip install .` + `used_by` klasorundeki Python kodunun ice aktardigi uyeler; baska komut aynen kalir."""
    if install_command != "pip install .":
        return install_command
    names = {member.relative_to(repo_dir).as_posix(): _import_names(member) for member in _members(repo_dir)}
    if not names:
        return install_command
    files = [f for f in (repo_dir / used_by).rglob("*.py") if not _SKIP.intersection(f.parts)]
    code = "\n".join(read_text_any(f) for f in files)
    used = [path for path, modules in names.items() if _SAFE_PATH.fullmatch(path)
            and any(re.search(rf"(?:^\s*(?:from|import)\s+|['\"]){re.escape(m)}\b", code, re.MULTILINE) for m in modules)]
    return " ".join([install_command, *(f"./{path}" for path in used)])
