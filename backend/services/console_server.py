"""Fix #540: paketin konsol betigi web sunucusunu bir alt komutla (ya da dogrudan) aciyorsa komut kaynaktan uretilir.

olioDuan/CiteDeck `citedeck serve --port`, jolovicdev/shandu `shandu gui --port`, sting11k/erasedub `erasedub webui`,
mituan-ai/PaperBanana-CN `paperbanana-cn studio`, deadjoe/yue2_groove `yue2-groove --port`: kokte main.py/app.py yok,
algilayici komut bulamiyordu. Kanit kaynaktadir: alt komut adi sunucu adlarindan biri VE `--port` secenegi var; alt
komutsuz betikte ise `--port` secenegi ile sunucu cagrisi ayni modulde. Biri eksikse komut uydurulmaz.
"""
import ast
import re
import tomllib
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services.console_script_start import _MAX_MODULES, _imports, _module_file
from backend.services.stack_info import read_text_any

# Tercih sirasi: acikca web olan adlar once; `serve` bir API de olabilir ama yine HTTP sunucusudur.
UI_COMMANDS = ("webui", "web-ui", "web", "gui", "ui", "studio", "dashboard")
SERVER_COMMANDS = (*UI_COMMANDS, "serve", "server", "runserver")
_SERVES = re.compile(r"\.launch\(|\buvicorn\.run\(|\bserve_forever\(|\bweb\.run_app\(|\bui\.run\(|\bapp\.run\(")
_QUIET_FLAGS = (("--no-browser", "--no-open", "--headless"), ("--no-preload",))  # tarayici acma; model on yuklemesi
_PORT_ENV = re.compile(r"environ(?:\.get\(\s*|\[)[\"'](SERVER_PORT|APP_PORT|WEB_PORT|UI_PORT|HTTP_PORT|PORT)[\"']"
                       r"|getenv\(\s*[\"'](SERVER_PORT|APP_PORT|WEB_PORT|UI_PORT|HTTP_PORT|PORT)[\"']")
_SCRIPT_NAME = re.compile(r"[A-Za-z0-9][\w.-]*")


class ConsoleServer(NamedTuple):
    script: str
    command: str  # port ve ana makine secenekleri dahil calistirma komutu
    install: str
    module: str


def _pyproject(repo_dir: Path) -> dict:
    try:
        return tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return {}


def _scripts(data: dict) -> dict[str, tuple[str, str]]:
    """{betik: (modul, nesne)}."""
    poetry = (data.get("tool") or {}).get("poetry") or {}
    tables = ((data.get("project") or {}).get("scripts"), poetry.get("scripts"))
    out: dict[str, tuple[str, str]] = {}
    for table in tables:
        for name, value in (table.items() if isinstance(table, dict) else ()):
            if isinstance(value, str) and ":" in value and _SCRIPT_NAME.fullmatch(name):
                module, attr = value.split("[", 1)[0].split(":", 1)
                out.setdefault(name, (module.strip(), attr.strip()))
    return out


def _parse(path: Path) -> Optional[tuple[str, ast.Module]]:
    try:
        text = read_text_any(path).lstrip("\ufeff")
        return text, ast.parse(text)
    except (OSError, SyntaxError, ValueError, RecursionError):
        return None


def _strings(node: ast.AST) -> set[str]:
    return {p for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and n.value.startswith("--") for p in n.value.split("/")}


def _first_str(call: ast.Call) -> Optional[str]:
    arg = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "name"), None)
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None


def _decorated_commands(tree: ast.Module) -> dict[str, set[str]]:
    """click/typer: `@app.command("gui")` ya da `@app.command()` + islev adi -> secenek adlari."""
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for deco in node.decorator_list:
            if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute) and deco.func.attr == "command"):
                continue
            name = _first_str(deco) or node.name.replace("_", "-")
            options = {o for d in node.decorator_list for o in _strings(d)} | _strings(node.args)
            args = [*node.args.args, *node.args.kwonlyargs]
            out[name] = options | {"--" + a.arg.replace("_", "-") for a in args}
    return out


def _argparse_commands(tree: ast.Module) -> dict[str, set[str]]:
    """argparse: `p = sub.add_parser("serve")` ardindan `p.add_argument("--port")`. Anahtar "" = kok ayristirici."""
    out: dict[str, set[str]] = {}
    current: dict[str, str] = {}
    nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.Call))]
    for node in sorted(nodes, key=lambda n: (n.lineno, isinstance(n, ast.Call), n.col_offset)):
        if isinstance(node, ast.Assign):
            call, target = node.value, node.targets[0]
            if not (isinstance(call, ast.Call) and isinstance(target, ast.Name)):
                continue
            called = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
            if called == "add_parser":
                current[target.id] = _first_str(call) or "?"
                out.setdefault(current[target.id], set())
            elif called == "ArgumentParser":
                current[target.id] = ""
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument":
            owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
            if owner in current:
                out.setdefault(current[owner], set()).update(_strings(node))
    return out


def _closure(repo_dir: Path, module: str):
    """Betik modulu ve ayni paketten ice aktardiklari: (modul, metin, agac)."""
    queue, seen = [module], set()
    while queue and len(seen) < _MAX_MODULES:
        name = queue.pop(0)
        path = None if name in seen else _module_file(repo_dir, name)
        seen.add(name)
        parsed = _parse(path) if path else None
        if parsed is None:
            continue
        yield name, *parsed
        queue += [m for m in _imports(parsed[0], name, path.name == "__init__.py") if m not in seen]


def _arguments(options: set[str], port: int) -> str:
    host = " --host 0.0.0.0" if "--host" in options else ""
    quiet = [next((flag for flag in group if flag in options), "") for group in _QUIET_FLAGS]
    return " ".join([f"{host} --port {port}", *filter(None, quiet)])


def _server_command(repo_dir: Path, script: str, module: str, port: int) -> Optional[str]:
    path = _module_file(repo_dir, module)
    parsed = _parse(path) if path else None
    if parsed is None:
        return None
    commands = {**_argparse_commands(parsed[1]), **_decorated_commands(parsed[1])}
    for name in SERVER_COMMANDS:
        if "--port" in commands.get(name, ()):
            return f"{script} {name}{_arguments(commands[name], port)}"
    if any(name for name in commands):  # alt komutlu arac; sunucu alt komutu yok -> CLI, komut uydurulmaz
        return None
    modules = list(_closure(repo_dir, module))
    for _, text, tree in modules:
        options = _argparse_commands(tree).get("", set())
        if "--port" in options and _SERVES.search(text):
            return f"{script}{_arguments(options, port)}"
    if not _SERVES.search(parsed[0]):
        return None
    env = next((m.group(1) or m.group(2) for _, text, _t in modules if (m := _PORT_ENV.search(text))), None)
    return f"{env}={port} {script}" if env else None  # kekzl/PromptMill: secenek yok, port SERVER_PORT'tan


def _declared_indexes(data: dict) -> list[str]:
    """Deponun `[tool.uv.sources]` ile bir pakete bagladigi https paket dizinleri (PromptMill: llama-cpp-python cpu).

    pip bu ayari okumaz; dizin verilmezse paket kaynaktan derlenmeye calisilir."""
    uv = (data.get("tool") or {}).get("uv") or {}
    indexes, sources = uv.get("index") or [], uv.get("sources") or {}
    if not isinstance(indexes, list) or not isinstance(sources, dict):
        return []
    used = {s.get("index") for s in sources.values() if isinstance(s, dict)}
    urls = [i.get("url") for i in indexes if isinstance(i, dict) and i.get("name") in used]
    return [u for u in urls if isinstance(u, str) and re.fullmatch(r"https://[\w./-]+", u)]


def _install(data: dict, command: str) -> str:
    """Alt komutla ayni adli istege bagli bagimlilik kumesi varsa (`webui = ["gradio"]`) onunla kurulur."""
    extras = (data.get("project") or {}).get("optional-dependencies") or {}
    words = command.split()
    extra = words[1] if len(words) > 1 and words[1] in extras else None
    indexes = "".join(f" --extra-index-url {u}" for u in _declared_indexes(data))
    return f"pip install .[{extra}]{indexes}" if extra else f"pip install .{indexes}"


def venv_script(python_bin: Path, name: str) -> Optional[str]:
    """Kurulan paketin konsol betigi sanal ortamin betik klasorundedir ve PATH'te degildir; varsa tam yolu."""
    if not _SCRIPT_NAME.fullmatch(name):
        return None
    found = next((f for f in (python_bin.parent / f"{name}.exe", python_bin.parent / name) if f.is_file()), None)
    return str(found) if found else None


def console_server(repo_dir: Path, port: int) -> Optional[ConsoleServer]:
    data = _pyproject(repo_dir)
    for script, (module, _attr) in _scripts(data).items():
        command = _server_command(repo_dir, script, module, port)
        if command:
            return ConsoleServer(script, command, _install(data, command), module)
    return None
