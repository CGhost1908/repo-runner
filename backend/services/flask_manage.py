"""Fix #474: Django olmayan `manage.py` (Click/Flask komut grubu) icin deponun kendi sunucu komutu.

opendatateam/udata: manage.py `from udata.commands import cli` yapip `cli(...)` cagiriyor; Django sayilip
`manage.py runserver 0.0.0.0:PORT` calistiriliyordu. Sunucu komutu udata/commands/serve.py icinde
`@cli.command(...) @click.option("--host") @click.option("--port") def serve`.
"""
import ast
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import iter_repo_files, read_text_any

NOTE = "Fix #474: manage.py Django değil; Click grubundaki sunucu komutu kullanıldı"
_NAMES = ("serve", "runserver", "run", "server")
_DJANGO = re.compile(r"\bdjango\b|execute_from_command_line|DJANGO_SETTINGS_MODULE", re.IGNORECASE)
_MAX_FILES = 200


def _option_names(fn: ast.FunctionDef) -> Optional[set[str]]:
    """`@x.command(...)` ile suslenen islevin secenek adlari; komut degilse None."""
    names, command = set(), False
    for dec in fn.decorator_list:
        call = dec if isinstance(dec, ast.Call) else None
        target = call.func if call else dec
        attr = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else ""
        command = command or attr == "command"
        if call and attr == "option":
            names |= {a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    return names if command else None


def _group_prefix(tree: ast.Module, fn: ast.FunctionDef) -> str:
    """Fix #543: komut ayni dosyadaki bir alt grubun altindaysa grubun adi (yfge/ai-video-studio: `@manage.group() def
    server` + `@server.command() def run` -> `manage.py server run`). `@click.group()` kok gruptur, ad eklenmez."""
    groups = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    words, current = [], fn
    for _ in range(4):
        owner = next((d.func.value.id for d in current.decorator_list if isinstance(d, ast.Call)
                      and isinstance(d.func, ast.Attribute) and d.func.attr in ("command", "group")
                      and isinstance(d.func.value, ast.Name)), None)
        if owner is None or owner == "click" or owner not in groups or groups[owner] is current:
            break
        current = groups[owner]
        words.insert(0, owner.replace("_", "-"))
    return "".join(f"{w} " for w in words[1:])  # ilk halka kok grubun kendisidir


def _package_dirs(repo_dir: Path, text: str) -> list[Path]:
    dirs = []
    for m in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", text, re.M):
        path = repo_dir / Path(*m.group(1).split("."))
        if path.is_dir():
            dirs.append(path)
    return dirs


def serve_command(repo_dir: Path, entry: str, port: int) -> Optional[str]:
    """`python manage.py <komut> --host 0.0.0.0 --port N`; dosya Django ise ya da kesin komut yoksa None."""
    try:
        text = read_text_any(repo_dir / entry)
    except OSError:
        return None
    if _DJANGO.search(text):
        return None
    files = [repo_dir / entry]
    for d in _package_dirs(repo_dir, text):
        files += list(iter_repo_files(d, (".py",), max_files=_MAX_FILES))
    found: dict[str, tuple[set[str], str]] = {}
    for f in files:
        try:
            tree = ast.parse(read_text_any(f).lstrip("\ufeff"))
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        for node in tree.body:
            options = _option_names(node) if isinstance(node, ast.FunctionDef) and node.name in _NAMES else None
            if options and "--port" in options:
                found.setdefault(node.name, (options, _group_prefix(tree, node)))
    name = next((n for n in _NAMES if n in found), None)
    if name is None:
        return None
    options, prefix = found[name]
    host = " --host 0.0.0.0" if "--host" in options else ""
    return f"python {entry} {prefix}{name}{host} --port {port}"
