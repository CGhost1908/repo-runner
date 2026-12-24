"""Fix #470: kok betigin actigi arayuz catisi (gradio, streamlit, nicegui) kurulmamissa kurulacak paket.

jiahuang-ai/PVI-DPO: app.py `try: import gradio ... except ImportError: raise SystemExit('... pip install -e ".[app]"')`;
gradio yalniz `[project.optional-dependencies] app` icinde (`gradio>=5.0,<6`). shlokchorge/Fine-Tuning-QWEN2vl: app.py
gradio'yu dogrudan ice aktariyor, hicbir yerde bildirmiyor. Surum siniri depoda yaziyorsa o kullanilir.
Yalniz kokteki *.py dosyalari okunur; import'suz da calisabilen betik (except dali devam ediyorsa) sayilmaz.
"""
import ast
import re
import tomllib
from pathlib import Path

from backend.services.stack_info import read_text_any

UI_FRAMEWORKS = ("gradio", "streamlit", "nicegui")
_MAX_FILES = 60


def _aborts(handler: ast.ExceptHandler) -> bool:
    """except dali programi bitiriyor mu: `raise ...` ya da `sys.exit()` / `exit()` / `quit()`."""
    for node in handler.body:
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            fn = node.value.func
            if (fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")) in ("exit", "quit", "_exit"):
                return True
    return False


def _imported(nodes) -> set[str]:
    out: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
        elif isinstance(node, ast.Try) and node.handlers and all(_aborts(h) for h in node.handlers):
            out |= _imported(node.body)
    return out


def _declared_spec(repo_dir: Path, name: str) -> str:
    """`[project.optional-dependencies]` icindeki surum sinirli satir; yoksa yalin ad. Yalniz ad + surum bicimi alinir."""
    try:
        data = tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return name
    groups = (data.get("project") or {}).get("optional-dependencies")
    for specs in groups.values() if isinstance(groups, dict) else ():
        for spec in specs if isinstance(specs, list) else ():
            text = re.sub(r"\s+", "", str(spec).split(";")[0])
            if re.fullmatch(rf"{name}(?:\[[\w,-]+\])?(?:[<>=!~]=?[\w.*]+(?:,[<>=!~]=?[\w.*]+)*)?", text, re.IGNORECASE):
                return text
    return name


def required_packages(repo_dir: Path) -> dict[str, list[str]]:
    """{modul: [pip belirtimi]}: kok betiklerin zorunlu olarak ice aktardigi arayuz catilari."""
    found: set[str] = set()
    try:
        files = sorted(repo_dir.glob("*.py"))[:_MAX_FILES]
    except OSError:
        return {}
    local = {f.stem for f in files}
    for f in files:
        try:
            found |= _imported(ast.parse(read_text_any(f).lstrip("\ufeff")).body)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
    return {n: [_declared_spec(repo_dir, n)] for n in UI_FRAMEWORKS if n in found and n not in local}
