"""StackDetector parcasi: Python ve .NET projelerinin analizi."""
import ast
import os
import re
import tomllib
import warnings
from pathlib import Path
from typing import Optional, List

from backend.services import entry_requirements, port_guard
from backend.services.stack_info import (  # noqa: F401
    PY_PROJECT_FILES, PY_SERVICE_DIRS, REPO_SKIP_DIRS, StackInfo,
    find_python_service_dir, find_requirements, iter_repo_files, read_text_any,
)

_FIX119_NOTE = ("Fix #119: Streamlit/Gradio'yu içe aktaran kök/src/app dosyası yok; hayalet app.py komutu üretilmedi "
                "(uygulama bir paketin içinden ya da CLI ile açılıyor olabilir)")
_FIX75_NOTE = "Fix #75: giriş dosyası yok ve Python CLI/paket betiği var; hayalet fastapi/flask komutu üretilmedi"
_PY_CLI_SCRIPTS_RE = re.compile(r"^\s*\[(project\.scripts|tool\.poetry\.scripts)\]", re.MULTILINE)
_PEP508_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_DOTNET_DEVTOOL_TOKENS = ("remotecontrol", "hotreload", "devserver")


def _is_dotnet_devtool_host(stem_lower: str) -> bool:
    """Return True if a .NET project stem names an internal IDE/devtool host."""
    if not stem_lower:
        return False
    parts = [p for p in re.split(r"[._-]+", stem_lower) if p]
    if any(tok in parts for tok in _DOTNET_DEVTOOL_TOKENS):
        return True
    return any(tok in stem_lower for tok in _DOTNET_DEVTOOL_TOKENS)


def _parse_pyproject_toml(repo_dir: Path) -> Optional[dict]:
    """Read and parse pyproject.toml with tomllib; return None on missing, unreadable, or invalid TOML."""
    pyproject = repo_dir / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        raw = pyproject.read_bytes()
        data = tomllib.loads(raw.decode("utf-8", errors="replace"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _is_exact_django_dep(spec: str) -> bool:
    """True when a PEP 508 dependency string names the exact `django` package (not django-foo)."""
    m = _PEP508_NAME_RE.match(spec)
    return bool(m and m.group(1).lower() == "django")


def _has_pyproject_django(data: dict) -> bool:
    """True when pyproject data declares `django` in [project].dependencies, [dependency-groups], or [tool.poetry.dependencies]."""
    project = data.get("project")
    if isinstance(project, dict):
        deps = project.get("dependencies")
        if isinstance(deps, list) and any(isinstance(d, str) and _is_exact_django_dep(d) for d in deps):
            return True

    dep_groups = data.get("dependency-groups")
    if isinstance(dep_groups, dict):
        for group in dep_groups.values():
            if isinstance(group, list) and any(isinstance(d, str) and _is_exact_django_dep(d) for d in group):
                return True

    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            poetry_deps = poetry.get("dependencies")
            if isinstance(poetry_deps, dict) and any(
                isinstance(k, str) and k.lower() == "django" for k in poetry_deps
            ):
                return True

    return False


def _pyproject_console_scripts(data: dict) -> List[str]:
    """Extract console script names from [project.scripts] and [tool.poetry.scripts] in order."""
    names: List[str] = []
    project = data.get("project")
    if isinstance(project, dict):
        scripts = project.get("scripts")
        if isinstance(scripts, dict):
            for k in scripts:
                if isinstance(k, str) and k.strip() and k not in names:
                    names.append(k)
    tool = data.get("tool")
    if isinstance(tool, dict):
        poetry = tool.get("poetry")
        if isinstance(poetry, dict):
            scripts = poetry.get("scripts")
            if isinstance(scripts, dict):
                for k in scripts:
                    if isinstance(k, str) and k.strip() and k not in names:
                        names.append(k)
    return names


def _strip_req_comments(text: str) -> str:
    """Strip `#` comments (full-line and inline) and blank lines from requirements text."""
    lines = []
    for line in text.splitlines():
        cleaned = line.split("#", 1)[0].strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _has_python_cli_scripts(repo_dir: Path) -> bool:
    """True when pyproject.toml defines [project.scripts]/[tool.poetry.scripts] or setup.py has console_scripts."""
    pyproject = repo_dir / "pyproject.toml"
    if pyproject.is_file():
        try:
            text = read_text_any(pyproject)
        except OSError:
            text = ""
        if _PY_CLI_SCRIPTS_RE.search(text):
            return True
    setup_py = repo_dir / "setup.py"
    if setup_py.is_file():
        try:
            text = read_text_any(setup_py)
        except OSError:
            text = ""
        if "console_scripts" in text:
            return True
    return False


_FASTAPI_APP = re.compile(r"^(\w+)\s*(?::\s*[\w.]+\s*)?=\s*(?:fastapi\.)?FastAPI\(", re.MULTILINE)
_ASGI_SERVERS = ("uvicorn", "hypercorn", "granian", "daphne", "fastapi[standard", "fastapi[all")
_FASTAPI_SCAN_DIRS = ("", "src", "app", "api", "backend", "server")
_FASTAPI_SKIP = ("test", "tests", "docs", "examples", "example", "scripts", "migrations", ".venv", "venv",
                 "node_modules", "site-packages")


# Fix #165: FastAPI disindaki ASGI nesneleri (ve dogrulamada kabul edilen uc bicim daha).
_ASGI_OBJ = re.compile(r"^(\w+)\s*(?::\s*[\w.]+\s*)?=\s*(?:\w+\.)*(?:FastAPI|Starlette|Litestar)\(", re.MULTILINE)
_APP_DECLARED = (
    re.compile(r"^app\s*(?::[^=\n]+)?=\s*(?:\w+\.)*(?:FastAPI|Starlette|Litestar)\(", re.MULTILINE),
    re.compile(r"^(?:async\s+)?def\s+app\s*\(", re.MULTILINE),
    # app = build() / create_app() fabrikasi (Fix #117 davranisi); ASGI olmadigi belli cagrilar haric
    re.compile(r"^app\s*(?::[^=\n]+)?=\s*(?!(?:\w+\.)*(?:Flask|Typer|Blocks|Interface|ChatInterface|Tk|QApplication)\()"
               r"(?:\w+\.)*\w+\(", re.MULTILINE),
    re.compile(r"^from\s+[\w.]+\s+import\s+(?:[^#(\n]*|\([^)]*)\bapp\b(?!\s+as\b)", re.MULTILINE),
)
_UI_CANDIDATES = ("main.py", "app.py", "server.py", "run.py", "launch.py", "demo.py", "webui.py")
_BROWSER_LAUNCHERS = ("chromium", "firefox", "webkit", "browser", "playwright", "p", "pw")


def _parse_py(path: Path) -> tuple[str, Optional[ast.Module]]:
    """(metin, agac); dosya yoksa ('', None), sozdizimi bozuksa agac None."""
    if not path.is_file():
        return "", None
    try:
        text = read_text_any(path).lstrip("\ufeff")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return text, ast.parse(text)
    except (OSError, SyntaxError, ValueError, RecursionError):
        return "", None


def _call_owner(node: ast.Call) -> str:
    """`a.b.run(...)` icin 'b'; `demo.launch` icin 'demo'."""
    value = node.func.value if isinstance(node.func, ast.Attribute) else None
    if isinstance(value, ast.Attribute):
        return value.attr
    return value.id if isinstance(value, ast.Name) else ""


def _ui_server_kind(path: Path, gradio_dep: bool) -> Optional[str]:
    """Dosya kendi sunucusunu baslatiyorsa 'gradio' (.launch) ya da 'nicegui' (ui.run)."""
    text, tree = _parse_py(path)
    if tree is None:
        return None
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        owner = _call_owner(node)
        if node.func.attr == "run" and owner == "ui" and "nicegui" in text:
            return "nicegui"
        if (node.func.attr == "launch" and owner.lower() not in _BROWSER_LAUNCHERS
                and (gradio_dep or "gradio" in text)):
            return "gradio"
    return None


def _ui_script(repo_dir: Path, gradio_dep: bool) -> Optional[tuple[str, str]]:
    """Fix #165: `python <dosya>` ile kendi sunucusunu acan betik -> (dosya, tur).

    Dosya cagriyi kendisi yapar ya da `__main__` korumasiyla, cagriyi yapan yerel modulu ice aktarir
    (licyk/qwen-tts-webui: launch.py -> qwen_tts_webui/main.py -> demo.launch).
    """
    files = [repo_dir / n for n in _UI_CANDIDATES]
    for sub in ("", "src", "app"):
        d = repo_dir / sub if sub else repo_dir
        files += sorted(f for f in d.glob("*.py") if f.name != "setup.py" and not f.name.startswith("test"))
    for f in dict.fromkeys(files):
        text, tree = _parse_py(f)
        if tree is None:
            continue
        rel = f.relative_to(repo_dir).as_posix()
        runnable = "__name__" in text or any(isinstance(n, (ast.Expr, ast.Assign, ast.With)) and any(
            isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in ("run", "launch")
            for c in ast.walk(n)) for n in tree.body)
        if not runnable:
            continue
        kind = _ui_server_kind(f, gradio_dep)
        if kind:
            return rel, kind
        if "__main__" not in text:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                kind = _ui_server_kind(repo_dir / (node.module.replace(".", "/") + ".py"), gradio_dep)
                if kind:
                    return rel, kind
    return None


# Fix #166: yalniz web sunucusu portu sayilan ortam degiskenleri (DB_PORT, SMTP_PORT vb. ezilmez)
_PORT_ENV_NAMES = ("PORT", "APP_PORT", "SERVER_PORT", "WEB_PORT", "UI_PORT", "HTTP_PORT",
                   "NICEGUI_PORT", "GRADIO_SERVER_PORT")


def _server_port_usage(path: Path) -> tuple[Optional[int], Optional[str]]:
    """Fix #166: betigin (sabit port literal'i, port ortam degiskeni). Sunucu cagrisi yoksa (None, None)."""
    _, tree = _parse_py(path)
    if tree is None:
        return None, None
    literal, env_name, serves = None, None, False
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            owner = node.value
            if (isinstance(owner, ast.Attribute) and owner.attr == "environ"
                    and node.slice.value in _PORT_ENV_NAMES):
                env_name = env_name or node.slice.value
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        attr, owner = node.func.attr, _call_owner(node)
        if (attr == "getenv" or (attr == "get" and owner == "environ")) and node.args:
            key = node.args[0]
            if isinstance(key, ast.Constant) and key.value in _PORT_ENV_NAMES:
                env_name = env_name or key.value
        if ((attr == "run" and owner in ("ui", "uvicorn", "app"))
                or (attr == "launch" and owner.lower() not in _BROWSER_LAUNCHERS)):
            serves = True
            for kw in node.keywords:
                if (literal is None and kw.arg in ("port", "server_port")
                        and isinstance(kw.value, ast.Constant) and type(kw.value.value) is int
                        and 1024 <= kw.value.value <= 65535):
                    literal = kw.value.value
    return (literal, env_name) if serves else (None, None)


def _apply_fixed_port(repo_dir: Path, info: StackInfo, port: int) -> StackInfo:
    """Fix #166: `python <dosya>` komutunda portu ortam degiskeniyle ver ya da koddaki sabit portu kullan.

    Uygulama dosyasina dokunulmaz; sabit port ve ortam degiskeni yoksa sonuc aynen doner.
    """
    tokens = (info.run_command or "").split()
    start = next((i for i, t in enumerate(tokens) if t == "python"), None)
    if start is None or len(tokens) <= start + 1 or not tokens[start + 1].endswith(".py"):
        return info
    if any(a == "--port" and b == str(port) for a, b in zip(tokens[start + 2:], tokens[start + 3:])):
        return info  # Fix #605: port komutta acikca verilmis (`manage.py server run --port 8301`); koddaki varsayilan gecersiz
    literal, env_name = _server_port_usage(repo_dir / tokens[start + 1])
    note = None
    if env_name:
        if not any(t.startswith(f"{env_name}=") for t in tokens[:start]):
            info.run_command = f"{env_name}={port} {info.run_command}"
            note = f"Fix #166: port {env_name} ortam değişkeninden okunuyor; {env_name}={port} verildi"
    elif literal and literal != port:
        if literal in port_guard.protected_ports():
            note = (f"Fix #166: kodda sabit port {literal} Repo Runner'a ait; sağlık kontrolü bu porta "
                    f"yönlendirilmedi (uygulama başlamayabilir)")
        else:
            info.port = literal
            note = (f"Fix #166: kodda sabit port {literal} var; sağlık kontrolü ve eşleme bu porta yapılır. "
                    f"Port başka bir süreçte doluysa çakışır (başlatmadan önce o port boşaltılır)")
    if note and note not in info.detected_files:
        info.detected_files = list(info.detected_files or []) + [note]
    return info


def _flask_script_launch(repo_dir: Path, entry: str, port: int) -> Optional[str]:
    """Fix #171: `flask --app <dosya>` icin dosyada yalniz ICE AKTARILMIS bir `create_app` varsa (bagimsiz nesne
    yok) Flask onu argumansiz cagirmaya calisip cokuyor ("Detected factory ... could not call it").
    Dosyada `if __name__ == "__main__"` korumasi varsa gercek giris betigin kendisidir: `python <dosya>`
    (goreli import'lu paket modulunde `python -m paket.modul`). Kosullar tutmazsa None -> komut degismez.
    """
    text, tree = _parse_py(repo_dir / entry)
    if tree is None:
        return None
    imported, defined, guarded, relative = False, False, False, False
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            relative = relative or node.level > 0
            if any(a.name == "create_app" and a.asname in (None, "create_app") for a in node.names):
                imported = True
            if any((a.asname or a.name) in ("app", "application") for a in node.names):
                return None
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ("create_app", "app", "application"):
            defined = True
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id in ("app", "application") for t in targets):
                return None
        elif (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
              and isinstance(node.test.left, ast.Name) and node.test.left.id == "__name__"):
            guarded = True
    if not (imported and guarded) or defined:
        return None
    if relative:
        parts = Path(entry).with_suffix("").parts
        if len(parts) < 2 or not all((repo_dir.joinpath(*parts[:i]) / "__init__.py").is_file()
                                     for i in range(1, len(parts))):
            return None
        return f"python -m {'.'.join(parts)}"
    if "--port" in text and "--host" in text:
        return f"python {entry} --host 0.0.0.0 --port {port}"
    return f"python {entry}"


def _toplevel_match(text: str, pattern: re.Pattern) -> Optional[re.Match]:
    """Fix #329: `pattern` eslesmesi yalniz ust duzey bir atama satirindaysa kabul edilir. Duz metin regex'i
    dize/docstring icindeki ornek kodu da yakaliyordu (VibeDoc: samples.py'deki `app = FastAPI(` ornegi gercek
    `app:app` yerine secildi). Dosya ayristirilamazsa eski davranis (ilk eslesme) korunur.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text.lstrip("\ufeff"))
    except (SyntaxError, ValueError, RecursionError):
        return pattern.search(text)
    lines = {n.lineno for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign))}
    for m in pattern.finditer(text):
        if text.count("\n", 0, m.start()) + 1 in lines:
            return m
    return None


def _fastapi_app_target(repo_dir: Path, preferred: Optional[str],
                        pattern: re.Pattern = _FASTAPI_APP) -> Optional[tuple[str, str, Optional[str]]]:
    """Fix #117: FastAPI nesnesinin tanimlandigi dosya -> (entrypoint, 'modul:degisken', app_dir).

    Aday dosya adi (main.py/app.py/server.py) yetmez: dosya FastAPI nesnesini tanimlamiyor olabilir ya da
    nesne baska bir dosyadadir (or. app/web.py). Once aday, sonra kok ve yaygin alt klasorler (en fazla iki
    seviye) taranir. src/ duzeninde modul src'ye gore yazilir ve uvicorn'a --app-dir src verilir.
    """
    def target(rel: str) -> Optional[tuple[str, str, Optional[str]]]:
        text = read_text_any(repo_dir / rel)
        m = _toplevel_match(text, pattern)
        if not m:
            return None
        app_dir = "src" if rel.startswith("src/") else None
        mod_rel = rel[4:] if app_dir else rel
        return rel, f"{mod_rel[:-3].replace('/', '.')}:{m.group(1)}", app_dir

    if preferred and (hit := target(preferred)):
        return hit
    for sub in _FASTAPI_SCAN_DIRS:
        base = repo_dir / sub if sub else repo_dir
        if not base.is_dir():
            continue
        files = sorted(base.glob("*.py")) + sorted(
            f for d in sorted(base.iterdir()) if d.is_dir() and d.name.lower() not in _FASTAPI_SKIP
            and not d.name.startswith(".") for f in d.glob("*.py")) if sub == "" else sorted(base.rglob("*.py"))
        for f in files:
            rel = f.relative_to(repo_dir).as_posix()
            if any(part.lower() in _FASTAPI_SKIP for part in rel.split("/")[:-1]) or f.name.startswith("test"):
                continue
            if hit := target(rel):
                return hit
    return None


def _relative_import_target(repo_dir: Path, entry: str, app_ref: str) -> Optional[tuple[str, str]]:
    """Fix #351: giris dosyasi modul duzeyinde `from .x import y` yapiyorsa 'main:app' paket disinda "attempted
    relative import with no known parent package" ile duser. Dizin adiyla nitelenmis modul ve --app-dir .. doner."""
    if "/" in entry or not entry.endswith(".py") or not repo_dir.name.isidentifier():
        return None
    try:
        tree = ast.parse(read_text_any(repo_dir / entry))
    except (SyntaxError, ValueError):
        return None
    if not any(isinstance(n, ast.ImportFrom) and n.level == 1 for n in tree.body):
        return None
    mod, _, var = app_ref.partition(":")
    return f"{repo_dir.name}.{mod}:{var}", ".."


class LanguageAnalyzeMixin:
    def _unverified_asgi(self, repo_dir: Path, port: int, has_dockerfile: bool, found_markers: List[str],
                         req_content: str, install_cmd: str, entry_content: str) -> Optional[StackInfo]:
        """Fix #165: dogrulanmis ASGI hedefi yok. None donerse sonraki cati dallari (Flask/Django) denenir."""
        ui = _ui_script(repo_dir, "gradio" in req_content)
        if ui:
            script, kind = ui
            env = f"GRADIO_SERVER_PORT={port} GRADIO_SERVER_NAME=0.0.0.0 " if kind == "gradio" else ""
            port_arg = f" --port {port}" if "--port" in read_text_any(repo_dir / script) and not env else ""
            framework, run_cmd = ("gradio" if kind == "gradio" else "generic_python"), f"{env}python {script}{port_arg}"
            note = f"Fix #165: doğrulanmış ASGI nesnesi yok; {script} kendi sunucusunu açıyor ({kind})"
        elif (repo_dir / "manage.py").is_file() or "flask" in entry_content:
            return None
        else:
            script, framework, run_cmd = None, "fastapi", None
            note = ("Fix #165: uvicorn hedefi doğrulanamadı (modül dosyasında FastAPI/Starlette/Litestar nesnesi "
                    "ya da app fabrikası yok); komut üretilmedi")
        if note not in found_markers:
            found_markers.append(note)
        if not any(s in req_content for s in _ASGI_SERVERS) and framework == "fastapi":
            install_cmd = f"{install_cmd} uvicorn"
        return StackInfo(framework=framework, is_standard=bool(run_cmd), install_command=install_cmd,
                         run_command=run_cmd, has_dockerfile=has_dockerfile, entrypoint=script,
                         detected_files=found_markers)

    def _analyze_python(self, repo_dir: Path, port: int, has_dockerfile: bool, found_markers: List[str]) -> StackInfo:
        info = self._analyze_python_stack(repo_dir, port, has_dockerfile, found_markers)
        info = entry_requirements.apply(repo_dir, info)  # Fix #620
        return _apply_fixed_port(repo_dir, info, port)

    def _analyze_python_stack(self, repo_dir: Path, port: int, has_dockerfile: bool,
                              found_markers: List[str]) -> StackInfo:
        req_content = ""
        req_name = find_requirements(repo_dir)
        if req_name:
            req_content = _strip_req_comments(read_text_any(repo_dir / req_name)).lower()
        elif (repo_dir / "pyproject.toml").is_file():
            # Fix #127: requirements dosyasi yoksa bagimliliklar pyproject.toml'dan okunur (andfanilo/streamlit-echarts:
            # dependencies = ["streamlit >= 1.53"], kokte demo_app.py; once generic_python/belirsiz kaliyordu).
            req_content = self._pyproject_deps_text(repo_dir / "pyproject.toml")

        install_cmd = f"pip install -r {req_name}" if req_name else "pip install ."

        entry = self._find_entrypoint(repo_dir, ["main.py", "app.py", "wsgi.py", "run.py", "server.py"])
        entry_content = ""
        if entry and (repo_dir / entry).exists():
            entry_content = (repo_dir / entry).read_text(encoding="utf-8", errors="ignore").lower()

        # Detect FastAPI
        is_fastapi = "fastapi" in req_content or "fastapi" in entry_content
        if is_fastapi:
            found = None
            fastapi_entry = self._find_entrypoint(repo_dir, ["main.py", "app.py", "server.py"])
            if fastapi_entry is None and _has_python_cli_scripts(repo_dir):
                if _FIX75_NOTE not in found_markers:
                    found_markers.append(_FIX75_NOTE)
            elif fastapi_entry is None and not req_name and _fastapi_app_target(repo_dir, None) is None:
                pass  # Fix #127: bagimlilik yalniz pyproject'ten geldi, FastAPI nesnesi yok -> hayalet main:app yok
            elif (fastapi_entry and _fastapi_app_target(repo_dir, fastapi_entry) is None
                  and "fastapi" not in read_text_any(repo_dir / fastapi_entry).lower()
                  and not re.search(r"^app\s*=", read_text_any(repo_dir / fastapi_entry), re.MULTILINE)):
                # Fix #140: mason369/AI-RVC - fastapi yalniz bagimlilik, app.py Gradio baslatiyor; 'uvicorn app:app'
                # "Attribute app not found" ile dustu. FastAPI nesnesi yok ve giris dosyasi FastAPI'yi anmiyorsa
                # algilama diger dallara (Gradio, genel Python) birakilir. Ust duzey 'app =' (fabrika) varsa korunur.
                # Fix #165: Gradio betigine port ortam degiskeniyle burada da verilir; digerleri alt dallara gider.
                ui = _ui_script(repo_dir, "gradio" in req_content)
                if ui and ui[1] == "gradio":
                    return self._unverified_asgi(repo_dir, port, has_dockerfile, found_markers,
                                                 req_content, install_cmd, entry_content)
            else:
                found = _fastapi_app_target(repo_dir, fastapi_entry)
                if not found:
                    # Fix #165: 'modul:app' yalniz dosya var ve app orada tanimliysa uretilir
                    candidate = fastapi_entry or "main.py"
                    if (repo_dir / candidate).is_file() and any(
                            p.search(read_text_any(repo_dir / candidate)) for p in _APP_DECLARED):
                        found = candidate, f"{candidate[:-3].replace('/', '.')}:app", None
                    else:
                        found = _fastapi_app_target(repo_dir, fastapi_entry, _ASGI_OBJ)
                if not found:
                    unverified = self._unverified_asgi(repo_dir, port, has_dockerfile, found_markers,
                                                       req_content, install_cmd, entry_content)
                    if unverified:
                        return unverified
            if found:
                fastapi_entry, app_ref, app_dir = found
                if app_dir is None and (pkg := _relative_import_target(repo_dir, fastapi_entry, app_ref)):
                    app_ref, app_dir = pkg  # Fix #351
                dir_arg = f" --app-dir {app_dir}" if app_dir else ""
                run_cmd = f"uvicorn {app_ref}{dir_arg} --host 0.0.0.0 --port {port}"
                # Fix #117: FastAPI sunucu getirmez; gereksinimlerde ASGI sunucusu yoksa uvicorn ayni pip komutuyla kurulur.
                fastapi_install = install_cmd if any(s in req_content for s in _ASGI_SERVERS) else f"{install_cmd} uvicorn"
                return StackInfo(
                    framework="fastapi",
                    is_standard=True,
                    install_command=fastapi_install,
                    run_command=run_cmd,
                    has_dockerfile=has_dockerfile,
                    entrypoint=fastapi_entry,
                    detected_files=found_markers
                )

        # Detect Flask
        is_flask = "flask" in req_content or "flask" in entry_content
        if is_flask:
            # Fix #541: application.py, WSGI barindiricilarinin (AWS EB) beklenen adi (real-time-charts-with-flask)
            flask_entry = self._find_entrypoint(repo_dir, ["app.py", "main.py", "wsgi.py", "run.py"])
            flask_entry = flask_entry or ("application.py" if (repo_dir / "application.py").is_file() else None)
            if flask_entry is None and _has_python_cli_scripts(repo_dir):
                if _FIX75_NOTE not in found_markers:
                    found_markers.append(_FIX75_NOTE)
            elif flask_entry is None and not req_name:
                pass  # Fix #127: bagimlilik yalniz pyproject'ten geldi ve giris dosyasi yok -> hayalet app.py uretilmez
            else:
                if flask_entry is None:  # Fix #264: hayalet app.py yerine diskte var olan tek ve kesin Flask modulu
                    from backend.services.flask_target import NOTE as _FLASK_NOTE, existing_flask_target
                    flask_entry = existing_flask_target(repo_dir)
                    if flask_entry:
                        found_markers.append(_FLASK_NOTE)
                if flask_entry is None:  # Fix #473
                    from backend.services.polyglot import dockerfile_stack
                    docker_info = dockerfile_stack(repo_dir, port, found_markers)
                    if docker_info:
                        return docker_info
                flask_entry = flask_entry or "app.py"
                run_cmd = f"flask --app {flask_entry} run --host=0.0.0.0 --port={port}"
                script_cmd = _flask_script_launch(repo_dir, flask_entry, port)
                if script_cmd:
                    run_cmd = script_cmd
                    found_markers.append(f"Fix #171: {flask_entry} içe aktarılmış create_app ve __main__ koruması taşıyor; "
                                         f"flask --app yerine betik komutu kullanıldı")
                return StackInfo(
                    framework="flask",
                    is_standard=True,
                    install_command=install_cmd,
                    run_command=run_cmd,
                    has_dockerfile=has_dockerfile,
                    entrypoint=flask_entry,
                    detected_files=found_markers
                )

        # Detect Django
        django_entry = self._find_entrypoint(repo_dir, ["manage.py"])
        if django_entry:
            from backend.services import flask_manage
            serve_cmd = flask_manage.serve_command(repo_dir, django_entry, port)
            if serve_cmd:
                found_markers.append(flask_manage.NOTE)
            run_cmd = serve_cmd or f"python {django_entry} runserver 0.0.0.0:{port}"
            return StackInfo(
                framework="flask" if serve_cmd else "django",
                is_standard=True,
                install_command=install_cmd,
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint=django_entry,
                detected_files=found_markers
            )

        # Fix #76: manage.py yok ama pyproject.toml içinde gerçek django bağımlılığı + console script var (ör. kolibri)
        pyproject_data = _parse_pyproject_toml(repo_dir)
        if pyproject_data and _has_pyproject_django(pyproject_data):
            script_names = _pyproject_console_scripts(pyproject_data)
            readme_args, readme_note = None, None
            if script_names:
                from backend.services.console_script_start import has_start_command
                from backend.services.readme_args import readme_cli_plan

                readme_args, readme_note = readme_cli_plan(repo_dir, script_names, port=port)
                if not readme_args and not has_start_command(repo_dir, script_names[0]):
                    found_markers.append(f"Fix #469: {script_names[0]} betiğinin kaynağında `start` komutu yok; uydurulmadı")
                    script_names = []
            if script_names:
                script = script_names[0]
                run_cmd = f"{script} {readme_args}" if readme_args else f"{script} start"
                django_install = install_cmd if req_content else "pip install ."
                fix76_note = (
                    f"Fix #76: pyproject.toml django bağımlılığı ve console script ({script}) ile Django uygulaması tanındı"
                )
                if fix76_note not in found_markers:
                    found_markers.append(fix76_note)
                if readme_note and readme_note not in found_markers:
                    found_markers.append(readme_note)
                return StackInfo(
                    framework="django",
                    is_standard=True,
                    install_command=django_install,
                    run_command=run_cmd,
                    has_dockerfile=has_dockerfile,
                    entrypoint=script,
                    detected_files=found_markers,
                )

        # Fix #875: kökte manage.py yok; `example/` projesinin README'sinde belgelenen sunucu komutu (django-bolt `runbolt`)
        from backend.services.example_manage import NOTE as _EXAMPLE_NOTE, example_serve_command
        example_plan = example_serve_command(repo_dir, port)
        if example_plan:
            from backend.services.uv_workspace_members import with_used_members  # Fix #859
            found_markers.append(_EXAMPLE_NOTE.format(example_plan[1]))
            install_cmd = with_used_members(repo_dir, example_plan[1], install_cmd)
            return StackInfo(
                framework="django",
                is_standard=True,
                install_command=install_cmd,
                run_command=example_plan[0],
                has_dockerfile=has_dockerfile,
                entrypoint=f"{example_plan[1]}/manage.py",
                detected_files=found_markers
            )

        # Detect PyWebView (Desktop Webview App)
        if "pywebview" in req_content or "import webview" in entry_content:
            target_entry = entry or ("main.py" if (repo_dir / "main.py").exists() else None)
            return StackInfo(
                framework="pywebview",
                is_standard=bool(target_entry),
                install_command=install_cmd,
                run_command=f"python {target_entry}" if target_entry else None,
                has_dockerfile=has_dockerfile,
                entrypoint=target_entry,
                detected_files=found_markers
            )

        # Detect Streamlit
        if "streamlit" in req_content or "import streamlit" in entry_content:
            target_entry = self._find_importing_file(
                repo_dir, ("import streamlit", "from streamlit"), ["streamlit_app.py", "app.py", "main.py", "Home.py"]
            ) or entry
            from backend.services import streamlit_launcher
            target_entry = streamlit_launcher.launched_app(repo_dir, target_entry)  # Fix #806
            if target_entry is None and _FIX119_NOTE not in found_markers:
                found_markers.append(_FIX119_NOTE)
            return StackInfo(
                framework="streamlit",
                is_standard=True,
                install_command=install_cmd,
                run_command=(f"python -m streamlit run {target_entry} --server.port {port} --server.headless true"
                             if target_entry else None),
                has_dockerfile=has_dockerfile,
                entrypoint=target_entry,
                detected_files=found_markers
            )

        # Detect Gradio
        if "gradio" in req_content or "import gradio" in entry_content:
            target_entry = self._find_importing_file(
                repo_dir, ("import gradio", "from gradio"), ["app.py", "main.py", "demo.py"]
            ) or entry
            if target_entry is None and _FIX119_NOTE not in found_markers:
                found_markers.append(_FIX119_NOTE)
            return StackInfo(
                framework="gradio",
                is_standard=True,
                install_command=install_cmd,
                run_command=f"python {target_entry}" if target_entry else None,
                has_dockerfile=has_dockerfile,
                entrypoint=target_entry,
                detected_files=found_markers
            )

        # Generic Python
        if entry:
            run_cmd = f"python {entry} --port {port}" if "--port" in entry_content else f"python {entry}"
        else:
            run_cmd = None
        return StackInfo(
            framework="generic_python",
            is_standard=True if entry else False,
            install_command=install_cmd,
            run_command=run_cmd,
            has_dockerfile=has_dockerfile,
            entrypoint=entry,
            detected_files=found_markers
        )

    # Fix #68: örnek/doküman klasörleri (herhangi bir derinlikte) ve kökteki başka ekosistem işaretleri
    FIX68_SAMPLE_DIRS = frozenset(("docs", "doc", "examples", "example", "samples", "sample", "demo", "demos"))
    FIX68_ROOT_ECOSYSTEMS = (
        ("Cargo.toml", "Rust (Cargo.toml)"), ("go.mod", "Go (go.mod)"), ("package.json", "Node (package.json)"),
        ("pyproject.toml", "Python (pyproject.toml)"), ("requirements.txt", "Python (requirements.txt)"),
        ("Dockerfile", "Dockerfile"),
    )

    @classmethod
    def _fix68_is_sample(cls, p: Path, repo_dir: Path) -> bool:
        return bool({pt.lower() for pt in p.relative_to(repo_dir).parts[:-1]} & cls.FIX68_SAMPLE_DIRS)

    @classmethod
    def _fix68_root_ecosystem(cls, repo_dir: Path) -> Optional[str]:
        for marker, label in cls.FIX68_ROOT_ECOSYSTEMS:
            if (repo_dir / marker).is_file():
                return label
        return None

    def _analyze_dotnet(
        self,
        repo_dir: Path,
        port: int,
        has_dockerfile: bool,
        found_markers: List[str],
        detected_env_vars: List[dict]
    ) -> Optional[StackInfo]:
        skip_dirs = REPO_SKIP_DIRS - {"docs", "tests"}
        proj_files: List[Path] = []
        try:
            for p in iter_repo_files(repo_dir, (".csproj", ".fsproj", ".vbproj"), skip_dirs=skip_dirs):
                if len(p.relative_to(repo_dir).parts) > 5:
                    continue
                proj_files.append(p)
        except Exception:
            pass

        # Fix #68: docs/examples/samples/demo altındaki proje dosyaları düşük öncelikli; kökte başka bir
        # ekosistem işareti varsa birincil hedef olamaz (relatedb/relate: docs/api/dotnet/examples/*.csproj
        # kök Cargo.toml [workspace] + Dockerfile'ı eziyordu). Yalnızca örnek projesi olan repo değişmez.
        self._fix68_notes = []
        fix68_dropped = False
        root_eco = self._fix68_root_ecosystem(repo_dir)
        if root_eco:
            sample_projs = [p for p in proj_files if self._fix68_is_sample(p, repo_dir)]
            if sample_projs:
                fix68_dropped = True
                proj_files = [p for p in proj_files if p not in sample_projs]
                self._fix68_notes = [
                    f"Fix #68: örnek/doküman klasöründeki {p.relative_to(repo_dir).as_posix()} birincil hedef "
                    f"seçilmedi (kökte {root_eco} var)"
                    for p in sorted(sample_projs)[:3]
                ]

        if not proj_files:
            return None

        # Collect solution and project markers for UI display
        dotnet_markers = list(found_markers)
        try:
            for sln in list(repo_dir.glob("*.sln")) + list(repo_dir.glob("*.slnx")):
                if sln.name not in dotnet_markers:
                    dotnet_markers.append(sln.name)
        except Exception:
            pass
        if (repo_dir / "global.json").exists() and "global.json" not in dotnet_markers:
            dotnet_markers.append("global.json")

        def _build_cmd(rel: str) -> str:
            return f'dotnet build "{rel}"'

        def _run_cmd(rel: str, svc_port: int) -> str:
            return f'dotnet run --project "{rel}" --no-launch-profile --urls http://0.0.0.0:{svc_port}'

        has_aspire_host = False
        non_test_projs = []
        for p in sorted(proj_files, key=lambda x: x.relative_to(repo_dir).as_posix()):
            rel_posix = p.relative_to(repo_dir).as_posix()
            rel_parts_lower = [pt.lower() for pt in p.relative_to(repo_dir).parts[:-1]]
            stem_lower = p.stem.lower()
            content = ""
            try:
                content = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                pass
            content_lower = content.lower()

            is_test = (
                any(
                    pt in ("test", "tests", "specs", "benchmark", "benchmarks")
                    or pt.endswith((".benchmark", ".benchmarks"))
                    for pt in rel_parts_lower
                )
                or stem_lower.endswith((
                    "test",
                    "tests",
                    "spec",
                    "specs",
                    "integrationtests",
                    "functionaltests",
                    "unittests",
                    ".benchmark",
                    ".benchmarks",
                    "benchmark",
                    "benchmarks",
                ))
                or "microsoft.net.test.sdk" in content_lower
                or "<istestproject>true</istestproject>" in content_lower
                or "xunit" in content_lower
                or "nunit" in content_lower
                or "mstest.testframework" in content_lower
                or "benchmarkdotnet" in content_lower
            )
            if is_test:
                continue

            is_aspire_host = (
                "aspire.hosting.apphost" in content_lower
                or "<isaspirehost>true</isaspirehost>" in content_lower
                or "aspire.apphost.sdk" in content_lower
            )
            if is_aspire_host:
                has_aspire_host = True

            proj_dir = p.parent
            prog_cs = proj_dir / "Program.cs"
            prog_content = ""
            if prog_cs.exists():
                try:
                    prog_content = prog_cs.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    pass
            prog_lower = prog_content.lower()

            is_web_sdk = 'sdk="microsoft.net.sdk.web"' in content_lower or "sdk='microsoft.net.sdk.web'" in content_lower
            is_blazor_wasm = "microsoft.net.sdk.blazorwebassembly" in content_lower
            is_worker_sdk = "microsoft.net.sdk.worker" in content_lower
            # Gerileme (bank-api, 23 Aralik): acikca <OutputType>Library</OutputType> olan ve Program.cs'i
            # bulunmayan proje `dotnet run` ile calistirilamaz ("current OutputType is 'Library'"); Sdk.Web
            # olsa bile servis/web host sayilmaz.
            is_explicit_library = "<outputtype>library</outputtype>" in content_lower and not prog_cs.exists()
            is_web_host = not is_explicit_library and (
                is_web_sdk
                or "webapplication.createbuilder" in prog_lower
                or "configurewebhostdefaults" in prog_lower
                or "webhost.createdefaultbuilder" in prog_lower
            )
            is_exe = (
                "<outputtype>exe</outputtype>" in content_lower
                or "<outputtype>winexe</outputtype>" in content_lower
                or (prog_cs.exists() and not is_web_host and not is_blazor_wasm)
            )

            is_cli = is_aspire_host or (
                is_exe and not is_web_host and (
                    "system.commandline" in content_lower
                    or any(k in stem_lower for k in ("cli", "tool", "console", "dump"))
                )
            )

            has_ui = (
                (proj_dir / "Views").exists()
                or (proj_dir / "Pages").exists()
                or (proj_dir / "wwwroot").exists()
                or (proj_dir / "Components").exists()
                or "addcontrollerswithviews" in prog_lower
                or "addrazorpages" in prog_lower
                or "addserversideblazor" in prog_lower
                or "addrazorcomponents" in prog_lower
                or stem_lower in ("web", "webapp", "webui", "ui", "portal", "blazor", "client")
            )

            non_test_projs.append({
                "path": p,
                "rel_posix": rel_posix,
                "rel_dir": proj_dir.relative_to(repo_dir).as_posix() if proj_dir != repo_dir else ".",
                "name": p.stem,
                "stem_lower": stem_lower,
                "content_lower": content_lower,
                "is_aspire_host": is_aspire_host,
                "is_web_host": is_web_host,
                "is_blazor_wasm": is_blazor_wasm,
                "is_worker_sdk": is_worker_sdk,
                "is_exe": is_exe,
                "is_cli": is_cli,
                "has_ui": has_ui,
                "prog_lower": prog_lower,
                "is_sample": self._fix68_is_sample(p, repo_dir),  # Fix #68
            })

        # Fix #68: örnekler düşürüldükten sonra kalan .NET projeleri çalıştırılabilir değilse (yalnızca
        # kütüphane, ör. clients/dotnet/src/Relate.Net) kök ekosistem (Rust/Go/Node/Dockerfile) kazanır.
        if fix68_dropped and not any(
            p["is_web_host"] or p["is_blazor_wasm"] or p["is_exe"] or p["is_worker_sdk"] for p in non_test_projs
        ):
            return None

        if has_aspire_host:
            dotnet_markers.append(
                "Aspire AppHost bulundu (dashboard + Docker ister, doğrudan web projesi çalıştırılıyor)"
            )

        # Fix #549: urun NuGet araci (PackAsTool), web projesi yalniz samples/ altinda (dotnet-pilot) -> ornek uygulama degil
        # Fix #934: urun bir Razor bilesen kitapligiysa ona basvuran web projesi (docs sitesi) deponun uygulamasidir; depoda
        # bir de CLI araci olmasi onu elemez (blaizio/blaizio: PackAsTool CLI + bilesenler + docs/Blaizio.Docs)
        components = [p["path"].name.lower() for p in non_test_projs
                      if not p["is_sample"] and 'sdk="microsoft.net.sdk.razor"' in p["content_lower"]]
        shipped = [p for p in non_test_projs if not p["is_sample"] or (
            (p["is_web_host"] or p["is_blazor_wasm"]) and any(name in p["content_lower"] for name in components))]
        if len(shipped) < len(non_test_projs) and any("<packastool>true" in p["content_lower"] for p in shipped):
            non_test_projs = [{**p, "is_cli": p["is_cli"] or "<packastool>true" in p["content_lower"]} for p in shipped]

        if (
            non_test_projs
            and not any(p["is_web_host"] or p["is_blazor_wasm"] or p["has_ui"] for p in non_test_projs)
            and all(p["is_cli"] for p in non_test_projs)
            and not any(p["is_aspire_host"] for p in non_test_projs)
            and not any(p["is_worker_sdk"] for p in non_test_projs)
            # Fix #648: PackAsTool bir dotnet aracidir; Generic Host (stdio MCP sunucusu: Host.CreateApplicationBuilder +
            # WithStdioServerTransport) onu servis yapmaz. Web/worker/Aspire zaten yukaridaki kosullarla dislanir.
            and not any(
                k in p["prog_lower"]
                for p in non_test_projs
                if "<packastool>true" not in p["content_lower"]
                for k in ("host.createdefaultbuilder", "host.createapplicationbuilder", "backgroundservice")
            )
        ):
            return StackInfo(
                framework="cli",
                is_standard=True,
                install_command=None,
                run_command=None,
                services=[],
                has_dockerfile=has_dockerfile,
                detected_files=dotnet_markers
                + ["Tüm .NET projeleri CLI aracı (System.CommandLine / cli-tool-console-dump adlı Exe); çalıştırılacak sunucu yok"]
                + [p["rel_posix"] for p in non_test_projs[:4]],
                env_vars=detected_env_vars,
            )

        # CLI/tool/AppHost projects go last when other candidates exist (stable sort)
        # Fix #68: örnek/doküman klasöründeki projeler de sona (yalnızca örnek varsa yine seçilir)
        non_test_projs.sort(key=lambda x: (1 if x["is_cli"] else 0, 1 if x["is_sample"] else 0))

        if not non_test_projs:
            # Fallback if all projects looked like tests
            p = proj_files[0]
            rel_posix = p.relative_to(repo_dir).as_posix()
            rel_dir = p.parent.relative_to(repo_dir).as_posix() if p.parent != repo_dir else "."
            run_cmd = _run_cmd(rel_posix, port)
            return StackInfo(
                framework="dotnet",
                is_standard=True,
                install_command=_build_cmd(rel_posix),
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint=rel_posix,
                detected_files=dotnet_markers + [rel_posix],
                services=[{
                    "id": "backend",
                    "role": "backend",
                    "name": f".NET Service ({p.stem})",
                    "framework": "dotnet",
                    "working_dir": ".",
                    "install_command": _build_cmd(rel_posix),
                    "run_command": run_cmd,
                    "port": port,
                    "enabled": True
                }],
                env_vars=detected_env_vars
            )

        # Exclude Blazor WebAssembly projects that are already hosted by an ASP.NET Core Web project
        web_host_contents = [item["content_lower"] for item in non_test_projs if item["is_web_host"]]
        web_candidates = []
        for item in non_test_projs:
            if item["is_web_host"]:
                web_candidates.append(item)
            elif item["is_blazor_wasm"]:
                wasm_fname = item["path"].name.lower()
                is_hosted = any(wasm_fname in wc for wc in web_host_contents)
                if not is_hosted:
                    web_candidates.append(item)

        # Fix #81: büyük .NET kütüphane/SDK monoreposunda iç IDE/geliştirici aracı web hostlarını
        # (RemoteControl, HotReload, DevServer) ana web uygulaması sanma.
        if web_candidates:
            normal_web = [item for item in web_candidates if not _is_dotnet_devtool_host(item["stem_lower"])]
            devtool_web = [item for item in web_candidates if _is_dotnet_devtool_host(item["stem_lower"])]
            if normal_web:
                web_candidates = normal_web
            elif devtool_web:
                library_count = sum(
                    1
                    for item in non_test_projs
                    if not item["is_web_host"]
                    and not item["is_blazor_wasm"]
                    and not item["is_exe"]
                    and not item["is_worker_sdk"]
                )
                if library_count >= 5:
                    host_names = ", ".join(item["name"] for item in devtool_web[:2])
                    note = (
                        f"Fix #81: büyük .NET kütüphane monoreposundaki iç geliştirici host "
                        f"({host_names}) ana web uygulaması sayılmadı"
                    )
                    dotnet_markers.append(note)
                    return StackInfo(
                        framework="library",
                        is_standard=False,
                        install_command=None,
                        run_command=None,
                        has_dockerfile=has_dockerfile,
                        detected_files=dotnet_markers,
                        services=[],
                        env_vars=detected_env_vars,
                    )

        # Sort web candidates: UI web apps (especially named 'Web') first, then APIs
        def _web_sort_key(item: dict):
            exact_web = 0 if item["stem_lower"] in ("web", "webapp", "webui") else 1
            ui_score = 0 if item["has_ui"] else 1
            depth = len(Path(item["rel_posix"]).parts)
            return (1 if item["is_sample"] else 0, ui_score, exact_web, depth, item["rel_posix"])  # Fix #68

        web_candidates.sort(key=_web_sort_key)

        for item in (web_candidates or non_test_projs)[:4]:
            if item["rel_posix"] not in dotnet_markers:
                dotnet_markers.append(item["rel_posix"])

        services: List[dict] = []
        if web_candidates:
            has_multiple_web = len(web_candidates) > 1
            used_ports = {7000, 7001}

            for idx, item in enumerate(web_candidates[:3]):
                if idx == 0:
                    svc_port = port
                else:
                    svc_port = port + idx
                    while svc_port in used_ports:
                        svc_port += 1
                used_ports.add(svc_port)

                if has_multiple_web and idx == 0 and item["has_ui"]:
                    role = "frontend"
                    svc_id = "frontend"
                    svc_name = f"ASP.NET Core Web UI ({item['name']})"
                else:
                    role = "backend" if idx == 0 or not item["has_ui"] else "worker"
                    svc_id = "backend" if (idx == 0 or (idx == 1 and services[0]["role"] == "frontend")) else f"dotnet_{idx + 1}"
                    svc_name = (
                        f"ASP.NET Core Web App ({item['name']})"
                        if item["has_ui"]
                        else f"ASP.NET Core API ({item['name']})"
                    )

                run_cmd = _run_cmd(item["rel_posix"], svc_port)
                services.append({
                    "id": svc_id,
                    "role": role,
                    "name": svc_name,
                    "framework": "dotnet",
                    "working_dir": ".",
                    "install_command": _build_cmd(item["rel_posix"]),
                    "run_command": run_cmd,
                    "port": svc_port,
                    "enabled": True
                })

            # Also check if there is a Node/SPA frontend in frontend/, client/, ClientApp/, etc.
            if not any(s["role"] == "frontend" for s in services):
                fe_default_port = 5173 if port != 5173 else 3000
                fe_notes: list = []
                fe_svc = self._frontend_service_entry(self._detect_frontend_subservice(repo_dir, fe_default_port), fe_notes)
                if fe_svc:
                    services.append(fe_svc)
                elif fe_notes:  # Fix #158: komutsuz frontend dusurulur, nedeni notta kalir
                    dotnet_markers = list(dotnet_markers) + fe_notes

            primary = web_candidates[0]
            primary_svc = services[0]
            return StackInfo(
                framework="dotnet",
                is_standard=True,
                install_command=primary_svc["install_command"],
                run_command=primary_svc["run_command"],
                has_dockerfile=has_dockerfile,
                entrypoint=primary["rel_posix"],
                detected_files=dotnet_markers,
                services=services,
                env_vars=detected_env_vars
            )

        # Fallback: Console / Worker .NET project
        exe_candidates = [item for item in non_test_projs if item["is_exe"] or item["is_worker_sdk"]]
        if not exe_candidates:
            # Fix #79: çalıştırılabilir (Web/Worker/Exe) proje yoksa tümü kütüphane/analyzerdır;
            # bozuk/okunamayan .csproj (test_broken_csproj_alone_does_not_crash) eski yedeğe düşer.
            if any("<project" in item["content_lower"] for item in non_test_projs):
                note = "Fix #79: .NET çözümünde çalıştırılabilir (Web/Worker/Exe) proje yok; tümü kütüphane/analyzer (library)"
                return StackInfo(
                    framework="library",
                    is_standard=False,
                    install_command=None,
                    run_command=None,
                    has_dockerfile=has_dockerfile,
                    detected_files=dotnet_markers + [note],
                    services=[],
                    env_vars=detected_env_vars,
                )
            exe_candidates = non_test_projs
        primary = exe_candidates[0]
        run_cmd = f'dotnet run --project "{primary["rel_posix"]}"'
        return StackInfo(
            framework="dotnet",
            is_standard=True,
            install_command=_build_cmd(primary["rel_posix"]),
            run_command=run_cmd,
            has_dockerfile=has_dockerfile,
            entrypoint=primary["rel_posix"],
            detected_files=dotnet_markers,
            services=[{
                "id": "backend",
                "role": "backend",
                "name": f".NET Application ({primary['name']})",
                "framework": "dotnet",
                "working_dir": ".",
                "install_command": _build_cmd(primary["rel_posix"]),
                "run_command": run_cmd,
                "port": port,
                "enabled": True
            }],
            env_vars=detected_env_vars
        )


# Fix #168: web sunucusu olmayan JVM/Go deposu 'exit 0, port acilmadi' ile bitiyordu. Kuskuda None doner.
_JVM_WEB_BUILD = re.compile(
    r"starter-web|webmvc|webflux|starter-jersey|web-services|gateway|data-rest|graphql|actuator|tomcat|jetty|netty"
    r"|undertow|servlet|vaadin|ktor|javalin|vertx|quarkus|micronaut|grpc|websocket|hateoas|thymeleaf|freemarker"
    r"|mustache|springdoc|admin-starter|\bwar\b", re.IGNORECASE)
_JVM_WEB_SOURCE = re.compile(
    r"@(Rest)?Controller\b|@RequestMapping|@(Get|Post)Mapping|RouterFunction|HttpServer|ServerSocket|ServerBootstrap"
    r"|embeddedServer|@ServerEndpoint")
_GO_WEB_MODULE = re.compile(
    r"gin-gonic|labstack/echo|gofiber|go-chi|gorilla/|fasthttp|google\.golang\.org/grpc|kataras/iris|beego"
    r"|cloudwego|go-kratos|go-zero|gobuffalo|revel|gogf/|pocketbase|caddyserver|connectrpc|net/http")
_SKIP_DIRS = {".git", "vendor", "node_modules", "target", "build", "test", "testdata"}


def _source_texts(repo_dir: Path, suffixes: tuple) -> List[tuple[Path, str]]:
    out = []
    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            if name.endswith(suffixes):
                path = Path(root) / name
                try:
                    out.append((path, path.read_text(encoding="utf-8", errors="ignore")))
                except OSError:
                    pass
    return out


def jvm_go_non_web(repo_dir: Path, framework: str) -> Optional[tuple[str, str]]:
    """(out_of_scope sinifi, gerekce) ya da None. Yalniz kesin kanitla kapsam disi."""
    if any((repo_dir / n).exists() for n in ("Dockerfile", "docker-compose.yml", "compose.yaml", "package.json",
                                              "index.html")):
        return None
    if framework in ("java_maven", "java_maven_docker", "java_gradle", "java_gradle_docker"):
        builds = "\n".join(t for _, t in _source_texts(repo_dir, ("pom.xml", ".gradle", ".gradle.kts", ".versions.toml")))
        if "spring" not in builds or "boot" not in builds or _JVM_WEB_BUILD.search(builds):
            return None
        sources = _source_texts(repo_dir, (".java", ".kt"))
        code = "\n".join(t for _, t in sources)
        if _JVM_WEB_SOURCE.search(code) or not re.search(r"CommandLineRunner|ApplicationRunner", code):
            return None
        if any("server.port" in t for _, t in _source_texts(repo_dir, (".properties",))):
            return None
        kind = "library" if re.search(r"maven-publish|libs\.plugins\.publish|<distributionManagement>", builds) else "cli"
        return kind, "fix168: Spring Boot projesinde web sunucusu bagimliligi ya da denetleyici yok"
    if framework in ("go", "go_docker"):
        mods = _source_texts(repo_dir, ("go.mod",))
        if not mods or any(_GO_WEB_MODULE.search(t) for _, t in mods):
            return None
        sources = [(p, t) for p, t in _source_texts(repo_dir, (".go",)) if not p.name.endswith("_test.go")]
        if any(re.search(r'"net(/http)?"', t) for _, t in sources):
            return None
        # Kok paket kutuphane olmali (package main degil)
        root_packages = [m.group(1) for p, t in sources if p.parent == repo_dir
                         for m in [re.search(r"^package\s+(\w+)", t, re.MULTILINE)] if m]
        if not root_packages or "main" in root_packages:
            return None
        return "library", "fix168: kok paket kutuphane; hicbir Go dosyasi net/net/http kullanmiyor"
    return None
