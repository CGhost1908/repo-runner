"""Fix #905/#906: sabit eslemede olmayan, bildirilmemis dogrudan ice aktarimlar (YALNIZ ONERI; asla kurulmaz).

shlokchorge/Fine-Tuning-QWEN2vl: app.py:7 `import editdistance`, requirements'ta yok -> ModuleNotFoundError.
Yalniz deponun kendi kaynaginda yazan adlar alinir; kok *.py dosyalari ve onlarin dogrudan ice aktardigi depo
dosyalarindaki modul duzeyi kosulsuz `import X` / `from X import` taranir (try/except, if, def icindekiler alinmaz).
"""
import ast
import re
import sys
import tomllib
from pathlib import Path

from backend.services.stack_info import read_text_any

MAX_NAMES = 5
_MAX_FILES = 60
_SKIP = {"venv", ".venv", "env", "node_modules", ".git", "__pycache__", "site-packages", "build", "dist"}
# Ice aktarim adi dagitim adindan farkli bilinen eslemeler (e): sabit esleme zaten kapsamayanlar da buraya girer.
KNOWN_DIFFERENT = {
    "sklearn", "skimage", "attr", "attrs", "dateutil", "serial", "usb", "OpenSSL", "Crypto", "Cryptodome", "google",
    "MySQLdb", "magic", "git", "docx", "pptx", "jose", "yaml", "cv2", "PIL", "bs4", "dotenv", "jwt", "fitz", "faiss",
    "zmq", "lxml_html_clean", "win32api", "win32con", "win32com", "pythoncom", "pywintypes", "gi", "wx", "Image",
    "psycopg2", "markdown", "slugify", "ruamel", "nacl", "socks", "fastapi_utils", "mpl_toolkits", "pkg_resources",
    "setuptools", "distutils", "_distutils_hack",
}
_NAME_RE = re.compile(r"^([A-Za-z0-9]|[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9])$")


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name)) and name.isidentifier()


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _toplevel_imports(tree: ast.Module) -> set[str]:
    out: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
    return out


def _parse(path: Path):
    try:
        return ast.parse(read_text_any(path).lstrip("\ufeff"))
    except (OSError, SyntaxError, ValueError, RecursionError):
        return None


def _declared(repo_dir: Path) -> set[str]:
    names: set[str] = set()
    try:
        files = list(repo_dir.glob("requirements*.txt")) + list(repo_dir.glob("requirements/*.txt"))
    except OSError:
        files = []
    for f in files:
        try:
            for line in read_text_any(f).splitlines():
                m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line.split("#")[0])
                if m and not line.lstrip().startswith("-"):
                    names.add(_norm(m.group(1)))
        except OSError:
            continue
    try:
        data = tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return names
    proj = data.get("project") or {}
    specs = list(proj.get("dependencies") or [])
    for group in (proj.get("optional-dependencies") or {}).values():
        specs += list(group or [])
    for spec in specs:
        m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", str(spec))
        if m:
            names.add(_norm(m.group(1)))
    return names


def local_names(repo_dir: Path) -> set[str]:
    local: set[str] = set()
    try:
        for p in repo_dir.rglob("*.py"):
            rel = p.relative_to(repo_dir).parts[:-1]
            if any(part in _SKIP for part in rel):
                continue
            local.add(p.stem)
            local.update(rel)
    except OSError:
        pass
    return local


def candidates(repo_dir: Path, mapped: set[str]) -> tuple[list[str], list[str]]:
    """(kurulacak ilk MAX_NAMES ad, sinir nedeniyle atlananlar). `mapped`: sabit esleme anahtarlari."""
    try:
        roots = sorted(repo_dir.glob("*.py"))[:_MAX_FILES]
    except OSError:
        return [], []
    found: set[str] = set()
    for f in roots:
        tree = _parse(f)
        if tree is None:
            continue
        imports = _toplevel_imports(tree)
        found |= imports
        for mod in imports:  # dogrudan ice aktarilan depo dosyalari (tek adim)
            for cand in (repo_dir / f"{mod}.py", repo_dir / mod / "__init__.py"):
                sub = _parse(cand) if cand.is_file() else None
                if sub is not None:
                    found |= _toplevel_imports(sub)
    local = local_names(repo_dir)
    declared = _declared(repo_dir)
    stdlib = set(sys.stdlib_module_names)
    ok = sorted(
        n for n in found
        if n not in stdlib and n not in local and n not in mapped and n not in KNOWN_DIFFERENT
        and _norm(n) not in declared and valid_name(n)
    )
    return ok[:MAX_NAMES], ok[MAX_NAMES:]
