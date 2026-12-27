"""Fix #339: on yuz Vite `build.outDir` ile Python arka ucun paketindeki bir klasore derleniyorsa uygulama TEK servistir.

Sinyal (ikisi birden): (1) vite.config `outDir` repo icinde, on yuz klasorunun disinda bir klasoru gosterir ve o klasorun
ustu bir Python paketidir (`__init__.py`) ya da arka uc calisma dizinidir; (2) o paketin bir .py dosyasi klasoru adiyla
anar ve StaticFiles / Jinja2Templates / send_from_directory kullanir (arka uc klasoru mount eder ya da okur).
Sinyalde on yuz ayri servis olarak calistirilmaz: bir kez `<pm> install` + `<pm> run build` kosar, yalniz arka uc
calisir ve saglik kontrolu arka uc portuna gider. Sinyal yoksa hicbir sey degismez (bkz. plan_build_service).
"""
import re
from pathlib import Path
from typing import Optional

_CONFIG_NAMES = ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.mts", "vite.config.cjs")
_OUTDIR = re.compile(r"""\boutDir\s*:\s*(?:path\.\w+\([^)]*\)\s*\+\s*)?['"`]([^'"`]+)['"`]""")
_MOUNTS = re.compile(r"\b(StaticFiles|Jinja2Templates|send_from_directory|FileResponse)\b")
_SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".git", "tests", "test"}
_MAX_PY_FILES = 3000
_PMS = ("npm", "yarn", "pnpm", "bun")


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", text)


def vite_out_dir(fe_dir: Path) -> Optional[Path]:
    """vite.config icindeki sabit `outDir` degeri, on yuz klasorune gore cozulmus mutlak yol; yoksa None."""
    for name in _CONFIG_NAMES:
        cfg = fe_dir / name
        if not cfg.is_file():
            continue
        try:
            text = _strip_comments(cfg.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return None
        m = _OUTDIR.search(text)
        if not m:
            return None
        raw = m.group(1).strip()
        if not raw or re.match(r"^([A-Za-z]:|[\\/])", raw) or "${" in raw:
            return None
        return (fe_dir / raw).resolve()
    return None


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def backend_serves_dir(repo_dir: Path, out_dir: Path, backend_dir: Path) -> bool:
    """out_dir repo icinde, bir Python paketinin (ya da arka uc dizininin) altinda ve .py kodu onu mount ediyor/okuyor mu."""
    repo = repo_dir.resolve()
    if not _inside(out_dir, repo) or out_dir == repo:
        return False
    pkg = out_dir.parent
    if pkg == repo and backend_dir.resolve() != repo:
        return False
    if not ((pkg / "__init__.py").is_file() or (pkg != repo and _inside(pkg, backend_dir.resolve()))):
        return False
    name = out_dir.name
    quoted = re.compile(r"""['"]%s['"]""" % re.escape(name))
    seen = 0
    for py in sorted(pkg.rglob("*.py"), key=lambda f: (len(f.relative_to(pkg).parts), str(f))):  # ust dizin once
        if any(part in _SKIP_DIRS for part in py.relative_to(pkg).parts):
            continue
        seen += 1
        if seen > _MAX_PY_FILES:
            break
        try:
            text = py.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if _MOUNTS.search(text) and quoted.search(text):
            return True
    return False


def plan_build_service(repo_dir: Path, fe_svc: dict, backend_dir: Path) -> Optional[dict]:
    """Sinyal varsa on yuz servisi yerine gececek derleme-yalniz servis (run_command yok); yoksa None."""
    fe_dir = (repo_dir / (fe_svc.get("working_dir") or ".")).resolve()
    install = (fe_svc.get("install_command") or "").strip()
    pm = install.split()[0].lower() if install else ""
    if pm not in _PMS or not fe_svc.get("run_command"):
        return None
    try:
        import json
        scripts = json.loads((fe_dir / "package.json").read_text(encoding="utf-8")).get("scripts") or {}
    except (OSError, ValueError):
        return None
    if "build" not in scripts:
        return None
    out_dir = vite_out_dir(fe_dir)
    if out_dir is None or _inside(out_dir, fe_dir) or not backend_serves_dir(repo_dir, out_dir, backend_dir):
        return None
    return {
        "id": "frontend-build", "role": "build", "name": f"Frontend build -> backend static ({out_dir.name})",
        "framework": fe_svc.get("framework", "vite"), "working_dir": fe_svc.get("working_dir") or ".",
        "install_command": install, "build_command": f"{pm} run build", "run_command": None,
        "port": fe_svc.get("port"), "enabled": True,
        "note": "Fix #339: Vite outDir arka uc paketine derleniyor; on yuz ayri servis degil, bir kez derlenir ve arka uctan sunulur.",
    }
