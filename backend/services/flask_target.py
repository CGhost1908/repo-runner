"""Fix #264: `flask --app app.py` hedefi diskte yoksa yalniz var olan, kesin bir Flask modulu secilir.

ChurtLabs/FlintTrade: kokte app.py yok; algilayici hayalet `app.py` uretip `Error: Could not import 'app'.` (cikis 2)
aliyordu (Fix #127'nin req_name kolu). Aday sirasi: (1) modul seviyesinde `<ad> = Flask(__name__...)` atamasi olan TEK
dosya, (2) modul seviyesinde, zorunlu argumansiz `create_app`/`make_app` fabrikasi tanimlayan TEK dosya. Test dizinleri,
test_*.py ve conftest.py taranmaz. Birden cok ya da hic aday yoksa None doner ve cagiran eski davranisi (app.py) korur.
"""
import ast
import warnings
from pathlib import Path
from typing import Optional

from backend.services.stack_info import iter_repo_files, read_text_any

NOTE = "Fix #264: kökte flask giriş dosyası yok; diskte var olan tek Flask modülü seçildi"
_FACTORIES = ("create_app", "make_app")
_MAX_FILES = 600
_MAX_BYTES = 400_000
_TEST_DIRS = {"tests", "test", "testing", "__tests__", "docs", "doc", "examples", "example", "scripts"}


def _is_flask_instance(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
    return (name == "Flask" and bool(node.args) and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "__name__")


def _module_facts(path: Path) -> tuple[int, bool]:
    """(modul seviyesi Flask(__name__) atama sayisi, argumansiz create_app/make_app var mi)."""
    try:
        if path.stat().st_size > _MAX_BYTES:
            return 0, False
        text = read_text_any(path).lstrip("\ufeff")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError, RecursionError):
        return 0, False
    instances, factory = 0, False
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and _is_flask_instance(node.value):
            instances += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _FACTORIES:
            a = node.args
            required = len(a.posonlyargs) + len(a.args) - len(a.defaults)
            required += sum(1 for d in a.kw_defaults if d is None)
            factory = factory or required == 0
    return instances, factory


def existing_flask_target(repo_dir: Path) -> Optional[str]:
    """Depo kokune gore posix yol; tek ve kesin aday yoksa None."""
    instance_files: list[str] = []
    factory_files: list[str] = []
    for path in iter_repo_files(repo_dir, (".py",), max_files=_MAX_FILES):
        rel = path.relative_to(repo_dir)
        if any(p.lower() in _TEST_DIRS for p in rel.parts[:-1]):
            continue
        if path.name.startswith("test_") or path.name.endswith("_test.py") or path.name == "conftest.py":
            continue
        instances, factory = _module_facts(path)
        if instances == 1:
            instance_files.append(rel.as_posix())
        elif instances == 0 and factory:
            factory_files.append(rel.as_posix())
    if len(instance_files) == 1:
        return instance_files[0]
    if not instance_files and len(factory_files) == 1:
        return factory_files[0]
    return None
