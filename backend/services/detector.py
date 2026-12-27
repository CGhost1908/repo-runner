import ast
import json
import logging
import re
import shlex
import tomllib
from pathlib import Path
from typing import Optional, List

from backend.services.stack_info import (  # noqa: F401
    PY_PROJECT_FILES, PY_SERVICE_DIRS, StackInfo, find_python_service_dir, find_requirements, iter_repo_files,
    read_text_any, fix86_root_note, dockerfile_serves, runnable_example_project,
)
from backend.services.detector_gae import gae_signal
from backend.services.detector_native import native_signal
from backend.services.detector_node import NodeInspectMixin
from backend.services.detector_env import EnvScanMixin
from backend.services.detector_ai import AiScanMixin
from backend.services.detector_langs import LanguageAnalyzeMixin, _FIX75_NOTE, jvm_go_non_web


_SHELL_ONLY_BINS = frozenset({"bash", "/bin/bash", "sh", "/bin/sh", "zsh", "/bin/zsh"})
_IMPORT_SCAN_CHARS = 300_000
_WEB_ENTRY_CMDS = ("uvicorn", "gunicorn", "flask", "django", "streamlit", "gradio", "chainlit")


logger = logging.getLogger(__name__)


def _dockerfile_is_shell_only(path: Path) -> bool:
    """Return True when Dockerfile has no EXPOSE and its last CMD/ENTRYPOINT is an interactive shell."""
    if not path.is_file():
        return False
    instructions: List[str] = []
    buf = ""
    for raw in read_text_any(path).splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            buf = f"{buf} {stripped[:-1]}".strip()
            continue
        line = f"{buf} {stripped}".strip() if buf else stripped
        buf = ""
        instructions.append(line)
    if buf:
        instructions.append(buf)

    last_cmd_or_entry: Optional[str] = None
    for inst in instructions:
        if re.match(r"^EXPOSE\b", inst, re.I):
            return False
        m = re.match(r"^(?:CMD|ENTRYPOINT)\s+(.+)$", inst, re.I)
        if m:
            last_cmd_or_entry = m.group(1).strip()

    if not last_cmd_or_entry:
        return False

    tokens: Optional[List[str]] = None
    if last_cmd_or_entry.startswith("["):
        try:
            parsed = json.loads(last_cmd_or_entry)
            if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
                tokens = parsed
        except ValueError:
            tokens = None
    if tokens is None:
        try:
            tokens = shlex.split(last_cmd_or_entry)
        except ValueError:
            tokens = last_cmd_or_entry.split()

    if not tokens or tokens[0].strip() not in _SHELL_ONLY_BINS:
        return False
    return all(
        arg.startswith("-") and (arg.startswith("--") or "c" not in arg[1:])
        for arg in tokens[1:]
    )


def _is_nonempty_scripts_expr(expr: ast.AST) -> bool:
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        return len(expr.elts) > 0
    if isinstance(expr, ast.ListComp) and expr.generators:
        it = expr.generators[0].iter
        if isinstance(it, (ast.List, ast.Tuple, ast.Set)):
            return len(it.elts) > 0
        return True
    return False


def _setup_py_has_scripts(repo_dir: Path) -> bool:
    """Return True when setup.py defines a non-empty scripts=[...] list or assignment."""
    setup_py = repo_dir / "setup.py"
    if not setup_py.is_file():
        return False
    try:
        tree = ast.parse(read_text_any(setup_py))
    except (SyntaxError, ValueError, OSError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func_name = node.func.id if isinstance(node.func, ast.Name) else (
                node.func.attr if isinstance(node.func, ast.Attribute) else None
            )
            if func_name == "setup":
                for kw in node.keywords:
                    if kw.arg == "scripts" and _is_nonempty_scripts_expr(kw.value):
                        return True
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "scripts":
                    if _is_nonempty_scripts_expr(node.value):
                        return True
    return False


def _has_go_main(repo_dir: Path) -> bool:
    """Return True when the repo has a root or non-skipped subdirectory main.go."""
    if (repo_dir / "main.go").is_file():
        return True
    return any(p.name == "main.go" for p in iter_repo_files(repo_dir, (".go",), max_files=200))


_EXT_NAME = re.compile(r"^(flask|django|djangorestframework|drf|fastapi|starlette|streamlit|gradio|sanic|pyramid"
                       r"|tornado|quart|litestar|wagtail)[-_.]", re.IGNORECASE)


def _python_framework_extension(repo_dir: Path) -> bool:
    """Fix #127: paket adi bir web catisi eklentisi gibi (Flask-Security, django-*, streamlit-*) ya da PyPI
    siniflandiricisi 'Topic :: Software Development :: Libraries' ise depo bir kutuphanedir.

    Fix #823 (dj-bolt/django-bolt): README'sinde sunucu komutu belgelenen bir `example/` Django projesi varsa kutuphane
    sayilmaz (runnable_example_project)."""
    if runnable_example_project(repo_dir):
        return False
    for name in ("pyproject.toml", "setup.cfg", "setup.py"):
        f = repo_dir / name
        if not f.is_file():
            continue
        text = read_text_any(f)
        if "Topic :: Software Development :: Libraries" in text:
            return True
        m = re.search(r"""^\s*name\s*[=:]\s*["']?([\w.-]+)""", text, re.MULTILINE) or \
            re.search(r"""\bname\s*=\s*["']([\w.-]+)["']""", text)
        if m and _EXT_NAME.match(m.group(1)):
            return True
    return False


class StackDetector(NodeInspectMixin, EnvScanMixin, AiScanMixin, LanguageAnalyzeMixin):
    def _find_entrypoint(self, repo_dir: Path, candidates: List[str]) -> Optional[str]:
        # 1. Check root directory first
        for name in candidates:
            if (repo_dir / name).exists():
                return name
        # 2. Check common subdirectories (src/, app/, backend/, server/, api/)
        for sub in ["src", "app", "backend", "server", "api"]:
            sub_dir = repo_dir / sub
            if sub_dir.exists() and sub_dir.is_dir():
                for name in candidates:
                    if (sub_dir / name).exists():
                        return f"{sub}/{name}"
        return None

    def _find_importing_file(self, repo_dir: Path, needles: tuple, preferred: List[str]) -> Optional[str]:
        """Python file that imports a UI framework (streamlit/gradio): preferred names first, then any root/src *.py."""
        found = self._find_entrypoint(repo_dir, preferred)
        if found:
            return found
        for sub in ("", "src", "app"):
            d = repo_dir / sub if sub else repo_dir
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.py")):
                try:
                    # Fix #122: tek dosyalik uygulamalarda import fonksiyon icinde, dosyanin derinlerinde olabilir
                    # (job_hunter_agent.py: 129 KB, 'import streamlit' 94. KB'ta). Sinir 20 KB -> 300 KB.
                    head = f.read_text(encoding="utf-8", errors="ignore")[:_IMPORT_SCAN_CHARS]
                except OSError:
                    continue
                if any(n in head for n in needles):
                    return f.relative_to(repo_dir).as_posix()
        return None


    def analyze(self, repo_dir: Path, port: int = 8000) -> StackInfo:
        try:
            return self._analyze_checked(repo_dir, port)
        except Exception as exc:  # Fix #169: algilayici hatasi 500 olmaz; traceback gunluge yazilir
            logger.exception("Yigin algilama basarisiz: %s", repo_dir)
            note = f"algilanamadi: {type(exc).__name__}: {exc}"
            return StackInfo(framework="unknown", is_standard=False, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=[note], services=[], env_vars=[])

    def analyze_root_package(self, repo_dir: Path, port: int) -> StackInfo:
        """Fix #790: baska yigin secilse de yalniz kokteki package.json'un servisi (Node surumu uymuyorsa kapsayicida)."""
        pkg = self._inspect_package_json(repo_dir / "package.json", port)
        service = {"id": "frontend", "role": "frontend", "name": pkg["name"], "framework": pkg["framework"], "working_dir": ".",
                   "install_command": pkg["install_command"], "run_command": pkg["run_command"],
                   "port": pkg.get("port") or port, "enabled": True}
        info = StackInfo(framework="node", is_standard=True, install_command=service["install_command"],
                         run_command=service["run_command"], has_dockerfile=False, detected_files=["package.json"],
                         services=[service] if service["run_command"] else [], env_vars=[])
        return self._apply_node_era(info, repo_dir)

    def _analyze_checked(self, repo_dir: Path, port: int) -> StackInfo:
        backstage = self._detect_backstage(repo_dir)
        if backstage:
            return backstage
        node_cli_reason = self._node_cli_reason(repo_dir)
        if node_cli_reason:
            return StackInfo(framework="cli", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=[node_cli_reason],
                             services=[], env_vars=[])
        if self._is_node_library(repo_dir):
            return StackInfo(framework="library", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=(repo_dir / "Dockerfile").exists(), detected_files=["package.json"],
                             services=[], env_vars=[])
        gae_reason = gae_signal(repo_dir)
        if gae_reason:
            return StackInfo(framework="gae_platform", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=(repo_dir / "Dockerfile").exists(),
                             detected_files=[f"gae: {gae_reason}"], services=[], env_vars=[])
        native = native_signal(repo_dir)
        if native:
            return StackInfo(framework=native[0], is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=[native[1]], services=[], env_vars=[])
        self._fix68_notes = []
        info = self._analyze_raw(repo_dir, port)
        from backend.services.dotnet_docker import maybe_containerize
        info = maybe_containerize(info, repo_dir)  # Fix #135: kurulu olmayan .NET SDK ana surumu -> resmi imaj
        fix86 = fix86_root_note(repo_dir)  # Fix #86: kök araç-yalnız requirements.txt atlandı notu
        for note in self._fix68_notes + ([fix86] if fix86 else []):  # Fix #68: atlanan .NET projesi notu
            if note not in info.detected_files:
                info.detected_files = list(info.detected_files or []) + [note]
        ext_reason = self._browser_extension_signal(repo_dir, info)
        if ext_reason:
            return StackInfo(framework="browser_extension", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=(repo_dir / "Dockerfile").exists(),
                             detected_files=[ext_reason], services=[], env_vars=[])
        if (
            info.framework == "generic_python"
            and not (repo_dir / "Dockerfile").exists()
            and _FIX75_NOTE in (info.detected_files or ())
        ):
            return StackInfo(framework="cli", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=info.detected_files, services=[], env_vars=[])
        desktop_reason = self._python_desktop_reason(repo_dir, info)
        if desktop_reason:
            notes = list(info.detected_files or [])
            if desktop_reason not in notes:
                notes.append(desktop_reason)
            return StackInfo(
                framework="desktop",
                is_standard=True,
                install_command=None,
                run_command=None,
                has_dockerfile=info.has_dockerfile,
                entrypoint=info.entrypoint,
                detected_files=notes,
                services=[],
                env_vars=info.env_vars,
                ai_requirements=info.ai_requirements,
            )
        non_web = jvm_go_non_web(repo_dir, info.framework) if len(info.services or []) <= 1 else None
        if non_web:  # Fix #168
            return StackInfo(framework=non_web[0], is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=[non_web[1]], services=[], env_vars=[])
        from backend.services.scope_evidence import not_a_server
        tool = not_a_server(repo_dir, info)
        if tool:  # Fix #947-#949
            return StackInfo(framework=tool[0], is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=info.has_dockerfile, detected_files=[*(info.detected_files or []), tool[1]],
                             services=[], env_vars=[])
        from backend.services import compose_published_app, documented_entry, image_with_ui, no_command_rules
        web_ui = no_command_rules.web_ui_script(repo_dir, port, info)  # Fix #540
        if web_ui:
            return web_ui
        if self._is_python_library(repo_dir, info):
            return StackInfo(framework="library", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=info.detected_files, services=[], env_vars=[])
        if self._is_python_cli(repo_dir, info):
            return StackInfo(framework="cli", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=info.detected_files, services=[], env_vars=[])
        info = documented_entry.wrapped_asgi(repo_dir, port, info)  # Fix #557
        info = image_with_ui.prefer_image(repo_dir, port, info)  # Fix #562
        info = compose_published_app.prefer_image(repo_dir, port, info)  # Fix #651
        info = no_command_rules.apply(repo_dir, port, info)  # Fix #540+: komutsuz biten algilama
        return self._apply_node_era(info, repo_dir)

    EXT_MANIFEST_DIRS = ("", "app", "src", "public", "extension")
    EXT_MANIFEST_KEYS = (
        "permissions", "host_permissions", "background", "content_scripts",
        "browser_action", "page_action", "action", "chrome_url_overrides",
        "devtools_page", "omnibox",
    )
    NODE_WEB_SERVERS = frozenset(("express", "fastify", "next", "@nestjs/core", "koa"))

    @classmethod
    def _has_web_server(cls, repo_dir: Path, info: StackInfo) -> bool:
        """True when the repo contains a Node, Python, Go, Rust, or .NET web server."""
        for rel in ("package.json", "server/package.json", "backend/package.json", "api/package.json"):
            pkg = repo_dir / rel
            if not pkg.is_file():
                continue
            try:
                data = json.loads(read_text_any(pkg))
            except (ValueError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            for section in ("dependencies", "devDependencies"):
                deps = data.get(section)
                if isinstance(deps, dict) and any(k.lower() in cls.NODE_WEB_SERVERS for k in deps):
                    return True
        if info.framework in ("unknown", "static_html", "node"):
            return any((s.get("framework") or "") in ("express", "fastify", "nextjs", "nestjs", "koa")
                       for s in (info.services or []))
        if info.framework == "generic_python":
            deps = cls._python_deps_text(repo_dir)
            return any(re.search(rf"[\"'\s]{d}\b", deps) for d in cls.PY_WEB_DEPS)
        return True

    # Fix #303: kok paketi bir web uygulama catisi + dev/start betigi tasiyorsa alt klasordeki manifest.json
    # (PWA/dagitim varligi, test yardimcisi) eklenti kaniti degildir; eklenti araci varsa bu kural devreye girmez.
    WEB_APP_FRAMEWORK_DEPS = frozenset((
        "@sveltejs/kit", "vite", "nuxt", "astro", "@remix-run/dev", "@remix-run/react", "@remix-run/node",
        "@react-router/dev",
    ))
    EXT_TOOLING_DEPS = frozenset((
        "@crxjs/vite-plugin", "vite-plugin-web-extension", "@samrum/vite-plugin-web-extension", "wxt", "plasmo",
        "webextension-polyfill", "@types/chrome", "@types/webextension-polyfill", "web-ext", "crx",
    ))

    @classmethod
    def _root_is_web_app(cls, repo_dir: Path) -> bool:
        pkg = repo_dir / "package.json"
        if not pkg.is_file():
            return False
        try:
            data = json.loads(read_text_any(pkg))
        except (ValueError, OSError):
            return False
        if not isinstance(data, dict):
            return False
        names: set = set()
        for section in ("dependencies", "devDependencies"):
            deps = data.get(section)
            if isinstance(deps, dict):
                names.update(k.lower() for k in deps)
        if not (names & cls.WEB_APP_FRAMEWORK_DEPS) or (names & cls.EXT_TOOLING_DEPS):
            return False
        scripts = data.get("scripts")
        return isinstance(scripts, dict) and any(
            isinstance(scripts.get(k), str) and scripts[k].strip() for k in ("dev", "start")
        )

    @classmethod
    def _browser_extension_signal(cls, repo_dir: Path, info: StackInfo) -> Optional[str]:
        """Chrome/Firefox extension manifest (MV2/MV3) with no web server framework."""
        if cls._has_web_server(repo_dir, info):
            return None
        web_app = cls._root_is_web_app(repo_dir)
        for sub in cls.EXT_MANIFEST_DIRS:
            if sub and web_app:
                continue
            cand = (repo_dir / sub / "manifest.json") if sub else (repo_dir / "manifest.json")
            if not cand.is_file():
                continue
            try:
                data = json.loads(read_text_any(cand))
            except (ValueError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            mv = data.get("manifest_version")
            if not (isinstance(mv, int) and not isinstance(mv, bool) and mv in (2, 3)):
                continue
            matched = [k for k in cls.EXT_MANIFEST_KEYS if k in data]
            if not matched:
                continue
            rel = cand.relative_to(repo_dir).as_posix()
            return f"browser_extension: {rel} (manifest_version={mv}, {', '.join(matched)})"
        return None

    @staticmethod
    def _pyproject_deps_text(path: Path) -> str:
        """Extract lowercased runtime dependency strings from pyproject.toml, ignoring metadata."""
        raw = read_text_any(path)
        try:
            data = tomllib.loads(raw)
        except (tomllib.TOMLDecodeError, ValueError):
            return raw.lower()
        if not isinstance(data, dict):
            return ""
        items: List[str] = []
        proj = data.get("project")
        if isinstance(proj, dict):
            deps = proj.get("dependencies")
            if isinstance(deps, list):
                items.extend(d.lower() for d in deps if isinstance(d, str))
        tool = data.get("tool")
        if isinstance(tool, dict):
            poetry = tool.get("poetry")
            if isinstance(poetry, dict):
                p_deps = poetry.get("dependencies")
                if isinstance(p_deps, dict):
                    items.extend(k.lower() for k in p_deps if isinstance(k, str) and k.lower() != "python")
            flit = tool.get("flit")
            if isinstance(flit, dict):
                meta = flit.get("metadata")
                if isinstance(meta, dict):
                    reqs = meta.get("requires")
                    if isinstance(reqs, list):
                        items.extend(r.lower() for r in reqs if isinstance(r, str))
        return (" " + " ".join(items)) if items else ""

    @classmethod
    def _python_deps_text(cls, repo_dir: Path) -> str:
        parts = []
        for f in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"):
            p = repo_dir / f
            if not p.exists():
                continue
            parts.append(cls._pyproject_deps_text(p) if f == "pyproject.toml" else read_text_any(p).lower())
        return " ".join(parts)

    @classmethod
    def _is_python_cli(cls, repo_dir: Path, info: StackInfo) -> bool:
        """Komut satiri araci (prtabs): console script tanimli, web catisi yok. --port verilip HTTP beklenmez."""
        dockerfile = repo_dir / "Dockerfile"
        if dockerfile.exists() and not _dockerfile_is_shell_only(dockerfile):
            return False
        if info.framework.startswith("generic_python"):
            deps = cls._python_deps_text(repo_dir)
            pyproject = repo_dir / "pyproject.toml"
            raw_toml = read_text_any(pyproject).lower() if pyproject.exists() else ""
            has_scripts = (
                re.search(r"^\[(project\.scripts|tool\.poetry\.scripts)\]", raw_toml, re.M)
                or "console_scripts" in deps
                or _setup_py_has_scripts(repo_dir)
            )
            has_web_dep = any(re.search(rf"[\"'\s]{d}\b", deps) for d in cls.PY_WEB_DEPS)
            run_low = (info.run_command or "").lower()
            has_web_entry = any(k in run_low for k in _WEB_ENTRY_CMDS)
            return bool(has_scripts) and not has_web_dep and not has_web_entry
        if info.framework != "unknown":
            return False
        # Paket tanimi olmayan tek betik: argparse/click/typer kullaniyor, hicbir kok betik sunucu acmiyor.
        texts = [read_text_any(f)[:50000] for f in sorted(repo_dir.glob("*.py"))[:20]]
        cli = any(re.search(r"^\s*(import argparse|import click|import typer|from (click|typer) import)", t, re.M)
                  for t in texts)
        web = any(re.search(rf"\b({'|'.join(cls.PY_WEB_DEPS)}|http\.server|socketserver)\b", t) for t in texts)
        return cli and not web

    PY_WEB_DEPS = ("flask", "django", "fastapi", "streamlit", "gradio", "uvicorn", "aiohttp", "tornado",
                   "dash", "starlette", "sanic", "bottle", "panel", "chainlit")
    PY_GUI_DEPS = ("tkinter", "pyqt5", "pyqt6", "pyside2", "pyside6", "customtkinter", "wxpython", "kivy")
    _PY_GUI_IMPORT_RE = re.compile(
        r"\b(tkinter|PyQt5|PyQt6|PySide2|PySide6|customtkinter|wxPython|kivy)\b"
        r"|\bwx\.App\b|^\s*(?:import\s+wx\b|from\s+wx\b)",
        re.M,
    )
    _PY_CV2_IMSHOW_RE = re.compile(r"\bcv2\.imshow\s*\(")
    _PY_WEB_CODE_RE = re.compile(
        r"\b(" + "|".join(PY_WEB_DEPS) + r"|http\.server|socketserver)\b",
        re.I,
    )

    @classmethod
    def _python_desktop_reason(cls, repo_dir: Path, info: StackInfo) -> Optional[str]:
        """Python desktop GUI app (PyInstaller .spec, GUI toolkit, or cv2.imshow) with no web server."""
        if info.framework not in ("generic_python", "unknown"):
            return None

        deps = cls._python_deps_text(repo_dir)
        req_name = find_requirements(repo_dir)
        if req_name and req_name != "requirements.txt" and (repo_dir / req_name).is_file():
            deps = f"{deps} {read_text_any(repo_dir / req_name).lower()}".strip()

        if any(re.search(rf"(?:^|[\"'\s=<>~,;\[]){re.escape(d)}\b", deps) for d in cls.PY_WEB_DEPS):
            return None
        run_low = (info.run_command or "").lower()
        if any(k in run_low for k in _WEB_ENTRY_CMDS):
            return None

        py_texts: List[str] = []
        if info.entrypoint:
            work_sub = (info.services[0].get("working_dir") if info.services else None) or "."
            base_dir = (repo_dir / work_sub) if work_sub != "." else repo_dir
            ep = base_dir / info.entrypoint
            if ep.is_file():
                py_texts.append(read_text_any(ep)[:50000])
        if not py_texts:
            for sub in ("", "src"):
                d = repo_dir / sub if sub else repo_dir
                if d.is_dir():
                    for f in sorted(d.glob("*.py"))[:20]:
                        py_texts.append(read_text_any(f)[:50000])

        if any(cls._PY_WEB_CODE_RE.search(t) for t in py_texts):
            return None

        signals: List[str] = []
        specs = [p.name for p in sorted(repo_dir.glob("*.spec")) if p.is_file()]
        if specs:
            signals.append(specs[0])
        for lib in cls.PY_GUI_DEPS:
            if re.search(rf"(?:^|[\"'\s=<>~,;\[]){re.escape(lib)}\b", deps):
                signals.append(lib)
                break
        for t in py_texts:
            m_gui = cls._PY_GUI_IMPORT_RE.search(t)
            if m_gui:
                sig = m_gui.group(1) or m_gui.group(0).strip()
                if sig not in signals:
                    signals.append(sig)
                break
        if any(cls._PY_CV2_IMSHOW_RE.search(t) for t in py_texts):
            signals.append("cv2.imshow")

        if not signals:
            return None
        return f"desktop: Python GUI ({', '.join(signals)})"

    @classmethod
    def _is_python_library(cls, repo_dir: Path, info: StackInfo) -> bool:
        """Installable package the detector found no entry point for, with no web framework dependency."""
        if info.framework != "generic_python" or info.run_command or (repo_dir / "Dockerfile").exists():
            return False
        if not any((repo_dir / f).exists() for f in ("pyproject.toml", "setup.py", "setup.cfg")):
            return False
        if _setup_py_has_scripts(repo_dir):
            return False
        if _python_framework_extension(repo_dir):  # Fix #127: Flask/Django/Streamlit eklentisi web catisina bagimlidir
            return True
        deps = cls._python_deps_text(repo_dir)
        return not any(re.search(rf"[\"'\s]{d}\b", deps) for d in cls.PY_WEB_DEPS)

    @staticmethod
    def _is_node_library(repo_dir: Path) -> bool:
        """Publishable package with nothing to serve: no start/dev/serve script, but main/exports/files."""
        pkg = repo_dir / "package.json"
        if not pkg.exists() or (repo_dir / "Dockerfile").exists():
            return False
        try:
            data = json.loads(read_text_any(pkg))
        except ValueError:
            return False
        if not isinstance(data, dict):  # Fix #158: gecerli JSON ama sozluk degil
            return False
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        runnable = any(k in scripts for k in ("start", "dev", "serve", "preview", "develop"))
        publishable = any(k in data for k in ("main", "module", "exports", "files")) and not data.get("private")
        if not publishable and isinstance(data.get("workspaces"), list):
            # library monorepo: workspace root and every workspace package lack a runnable script
            pkgs = [p for pat in data["workspaces"] for p in repo_dir.glob(f"{pat}/package.json")]
            publishable = bool(pkgs) and not any(
                re.search(r'"(start|dev|serve|preview|develop)"\s*:', read_text_any(p)) for p in pkgs)
        return publishable and not runnable

    NODE_CLI_WEB_FRAMEWORKS = frozenset((
        "react", "vue", "svelte", "next", "nuxt", "vite", "astro",
        "@angular/core", "@angular/cli", "express", "fastify", "koa",
        "@nestjs/core", "hono", "@hono/node-server", "gatsby",
        "webpack-dev-server", "electron", "@backstage/cli",
        "react-scripts", "@vue/cli-service",
    ))
    NODE_CLI_DEV_SCRIPTS = ("dev", "serve", "preview", "develop")
    NODE_SUB_SERVICE_DIRS = ("frontend", "backend", "server", "client", "web", "api")
    NODE_SUB_SERVICE_MARKERS = (
        "package.json", "requirements.txt", "pyproject.toml",
        "main.py", "app.py", "go.mod", "Cargo.toml",
    )

    @classmethod
    def _node_cli_reason(cls, repo_dir: Path) -> Optional[str]:
        """Node CLI package with non-empty bin and no web framework, dev script, Dockerfile, or sub-service."""
        pkg = repo_dir / "package.json"
        if not pkg.is_file() or (repo_dir / "Dockerfile").exists():
            return None
        try:
            data = json.loads(read_text_any(pkg))
        except (ValueError, OSError):
            return None
        if not isinstance(data, dict):
            return None
        bin_val = data.get("bin")
        if isinstance(bin_val, str):
            if not bin_val.strip():
                return None
            bin_desc = f"bin={bin_val.strip()}"
        elif isinstance(bin_val, dict):
            bins = [k.strip() for k, v in bin_val.items()
                    if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()]
            if not bins:
                return None
            bin_desc = f"bin={','.join(bins[:3])}"
        else:
            return None
        if data.get("workspaces"):
            return None
        if any((repo_dir / sub / marker).is_file()
               for sub in cls.NODE_SUB_SERVICE_DIRS
               for marker in cls.NODE_SUB_SERVICE_MARKERS):
            return None
        scripts = data.get("scripts")
        if isinstance(scripts, dict) and any(k in scripts for k in cls.NODE_CLI_DEV_SCRIPTS):
            return None
        for section in ("dependencies", "devDependencies"):
            deps = data.get(section)
            if isinstance(deps, dict) and any(
                isinstance(k, str) and k.lower() in cls.NODE_CLI_WEB_FRAMEWORKS for k in deps
            ):
                return None
        return f"node_cli: package.json ({bin_desc})"

    def _apply_node_era(self, info: StackInfo, repo_dir: Path) -> StackInfo:
        """Old JS projects (node-sass, ts-node loaders, webpack 4) break on a much newer Node: containerize them."""
        from backend.services.env_manager import EnvManager
        from backend.services.node_pm import (CONTAINERIZE_BEHIND_MAJORS, containerize_node_service,
                                              docker_node_tag_exists, native_node_major, newer_node_major,
                                              node_image_tag, node_sass_container_major, required_node_major)
        native = native_node_major()
        date = EnvManager.repo_commit_date(repo_dir)
        changed = []
        for svc in info.services or []:
            if not svc.get("run_command"):  # Fix #158: komutsuz servis konteynerlenmez
                continue
            if not (svc.get("install_command") or "").split()[:1] in (["npm"], ["yarn"], ["pnpm"]):
                continue
            pkg_dir = (repo_dir / (svc.get("working_dir") or ".")).resolve()
            need = required_node_major(pkg_dir, date)
            if need and (native is None or native - need >= CONTAINERIZE_BEHIND_MAJORS):
                svc.update(containerize_node_service(svc, repo_dir, need))
                changed.append(svc)
            elif (sass := node_sass_container_major(pkg_dir, native)) and docker_node_tag_exists(str(sass)):
                # Fix #209: node-sass has no binding for the local Node major: build inside node:<newest supported>
                svc.update(containerize_node_service(svc, repo_dir, sass))
                changed.append(svc)
            elif (newer := newer_node_major(pkg_dir, native)) and docker_node_tag_exists(node_image_tag(pkg_dir, newer)):
                # Fix #224: declared Node major (strictly read) is NEWER than the local one: use node:<declared>
                svc.update(containerize_node_service(svc, repo_dir, newer))
                changed.append(svc)
        if len(info.services or []) == 1 and changed:
            info.install_command, info.run_command = changed[0]["install_command"], changed[0]["run_command"]
            info.framework = changed[0]["framework"]
        return info

    def _analyze_raw(self, repo_dir: Path, port: int = 8000) -> StackInfo:
        has_dockerfile = (repo_dir / "Dockerfile").exists() or (repo_dir / "docker-compose.yml").exists()
        detected_env_vars = self.scan_env_variables(repo_dir)
        detected_ai_reqs = self.scan_ai_requirements(repo_dir)

        common_markers = [
            "requirements.txt", "pyproject.toml", "Pipfile", "setup.py",
            "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
            "index.html", "main.py", "app.py", "manage.py", "server.js", "index.js",
            "src/app.py", "src/main.py", "app/main.py",
            "backend/requirements.txt", "backend/main.py", "backend/app.py",
            "frontend/package.json", "client/package.json", "web/package.json",
            "Dockerfile", "docker-compose.yml", ".env", ".env.example"
        ]
        found_markers = [m for m in common_markers if (repo_dir / m).exists()]

        # 1. Check Python Backend (root or a conventional service subfolder)
        py_sub = find_python_service_dir(repo_dir)

        if py_sub:
            py_dir = (repo_dir / py_sub).resolve() if py_sub != "." else repo_dir
            py_working_dir = py_sub
            py_stack = self._analyze_python(py_dir, port, has_dockerfile, found_markers)

            # Fix #111: Entry-point'siz generic_python (run_command=None) kök go.mod + main.go'yu gölgelemesin.
            if (
                py_stack.framework == "generic_python"
                and py_stack.run_command is None
                and (repo_dir / "go.mod").is_file()
                and _has_go_main(repo_dir)
            ):
                from backend.services.polyglot import analyze_polyglot
                poly_stack = analyze_polyglot(repo_dir, port, found_markers, detected_env_vars)
                if (
                    poly_stack
                    and poly_stack.framework in ("go", "go_docker")
                    and poly_stack.run_command
                    and poly_stack.services
                ):
                    note = "Python yalnız yardımcı (giriş noktası yok) → go.mod seçildi"
                    if note not in poly_stack.detected_files:
                        poly_stack.detected_files = list(poly_stack.detected_files) + [note]
                    poly_stack.ai_requirements = detected_ai_reqs
                    return poly_stack

            services = [
                {
                    "id": "backend",
                    "role": "backend",
                    "name": f"Backend Service ({py_stack.framework.upper()})",
                    "framework": py_stack.framework,
                    "working_dir": py_working_dir,
                    "install_command": py_stack.install_command,
                    "run_command": py_stack.run_command,
                    "port": py_stack.port or port,
                    "enabled": True
                }
            ]

            # Check if there is ALSO a Frontend service (e.g. frontend/package.json or root package.json)
            fe_default_port = 5173 if port != 5173 else 3000
            fe_notes: list = []
            fe_svc = self._frontend_service_entry(self._detect_frontend_subservice(repo_dir, fe_default_port), fe_notes)
            if fe_svc:
                from backend.services.vite_backend_outdir import plan_build_service
                # Fix #339: Vite outDir arka uc paketine derleniyorsa on yuz ayri servis degil, bir kez derlenir
                services.append(plan_build_service(repo_dir, fe_svc, py_dir) or fe_svc)
            elif fe_notes:  # Fix #158: komutsuz frontend dusurulur, nedeni kullaniciya gorunen notta kalir
                py_stack.detected_files = list(py_stack.detected_files or []) + fe_notes

            if py_stack.framework == "streamlit":
                from backend.services import streamlit_component_build
                build = streamlit_component_build.plan_build_service(repo_dir)  # Fix #805
                if build and build["working_dir"] not in {s.get("working_dir") for s in services}:
                    services.append(build)
            py_stack.services = services
            py_stack.env_vars = detected_env_vars
            py_stack.ai_requirements = detected_ai_reqs
            return py_stack

        # 2. Check .NET (C# / F# / VB.NET / ASP.NET Core / Blazor)
        dotnet_stack = self._analyze_dotnet(repo_dir, port, has_dockerfile, found_markers, detected_env_vars)
        if dotnet_stack:
            dotnet_stack.ai_requirements = detected_ai_reqs
            return dotnet_stack

        # 2b. Rust / Go / Java / Ruby / PHP / Deno / bare Dockerfile (native or containerized toolchain)
        from backend.services.polyglot import analyze_polyglot
        poly_stack = analyze_polyglot(repo_dir, port, found_markers, detected_env_vars)
        if poly_stack and poly_stack.framework != "dockerfile":  # bare-Dockerfile build is the last resort below
            poly_stack.ai_requirements = detected_ai_reqs
            return poly_stack

        # 3. Check Node.js (root or frontend/client subfolders)
        node_no_cmd_note: Optional[str] = None  # Fix #158
        package_json = repo_dir / "package.json"
        if package_json.exists():
            from backend.services.desktop_runner import is_tauri_repo
            from backend.services.detector_node import workspace_app_package
            app_pkg = workspace_app_package(repo_dir)  # Fix #121: kokte calistirma betigi yok -> monorepo uygulama paketi
            alt_kind = None
            from backend.services.detector_node import root_has_interactive_picker
            picker = app_pkg is None and root_has_interactive_picker(repo_dir)  # Fix #260
            if app_pkg is None and (picker or self._node_library_marker(repo_dir, package_json)):
                # Fix #244: kok kutuphane/CLI; kendi web sunucusu olan TEK playground/example/docs alt paketi once calisir
                from backend.services.detector_node import alt_subpackage_server
                alt = alt_subpackage_server(repo_dir)
                if alt:
                    app_pkg, alt_kind = alt
            pkg_info = self._inspect_package_json(app_pkg or package_json, port)
            svc_dir = app_pkg.parent.relative_to(repo_dir).as_posix() if app_pkg else "."
            if app_pkg:
                app_note = (f"Fix #121/#137: kök package.json'da dev/start/serve yok ya da CLI paketine yönleniyor; "
                            f"monorepo uygulama paketi '{svc_dir}' seçildi.")
                if alt_kind and picker:
                    app_note = (f"Fix #244/#260 (alt paket): kök dev betiği etkileşimli seçici; seçici yerine kendi web sunucusu "
                                f"olan {alt_kind} alt paketi '{svc_dir}' seçildi (öncelik playground > example > docs; eşitlikte yol sırası).")
                elif alt_kind:
                    app_note = (f"Fix #244 (alt paket): kök kütüphane/CLI; kendi web sunucusu olan {alt_kind} alt paketi "
                                f"'{svc_dir}' seçildi (öncelik playground > example > docs).")
                # Fix #158: paketin kendi notu (ornegin yerel arac notu) ezilmez
                pkg_info = {**pkg_info, "note": " ".join(n for n in (app_note, pkg_info.get("note")) if n)}
            if pkg_info.get("framework") == "desktop" or is_tauri_repo(repo_dir):
                notes = [pkg_info["note"]] if pkg_info.get("note") else (
                    ["desktop: Tauri (src-tauri)"] if is_tauri_repo(repo_dir) else []
                )
                return StackInfo(
                    framework="desktop",
                    is_standard=True,
                    install_command=None,
                    run_command=None,
                    has_dockerfile=has_dockerfile,
                    detected_files=found_markers + notes,
                    services=[],
                    env_vars=detected_env_vars,
                    ai_requirements=detected_ai_reqs,
                )
            run_cmd = pkg_info["run_command"]
            if run_cmd and not app_pkg and not dockerfile_serves(repo_dir):  # Fix #872: start betigi sunucusuz `main` dosyasi
                from backend.services.scope_rules import node_library_start
                lib_start = node_library_start(repo_dir, package_json)
                if lib_start:
                    return StackInfo(framework=lib_start[0], is_standard=True, install_command=None, run_command=None,
                                     has_dockerfile=has_dockerfile, detected_files=found_markers + [lib_start[1]],
                                     services=[], env_vars=detected_env_vars, ai_requirements=detected_ai_reqs)
            if run_cmd:
                svc = {
                    "id": pkg_info["role"],
                    "role": pkg_info["role"],
                    "name": pkg_info["name"],
                    "framework": pkg_info["framework"],
                    "working_dir": svc_dir,
                    "install_command": pkg_info["install_command"],
                    "run_command": run_cmd,
                    # Fix #262: betikteki sabit port (vite --port N, next dev -p N, PORT=N) servis portudur
                    "port": pkg_info.get("port") or port,
                    "enabled": True
                }
                if pkg_info.get("note"):
                    svc["note"] = pkg_info["note"]
                notes = [pkg_info["note"]] if pkg_info.get("note") else []
                services = [svc]
                from backend.services.node_air_go import air_go_split
                from backend.services.node_pm import detect_package_manager
                split = None if app_pkg else air_go_split(repo_dir, repo_dir, detect_package_manager(repo_dir), svc["port"])
                if split:  # Fix #870: `air` Go aracidir; o uye `go run` ile, web servisi ayri
                    web, go_svc = split
                    run_cmd = web["run_command"]
                    svc = {**svc, "run_command": run_cmd}
                    services, notes = [go_svc, svc], notes + [go_svc["note"]]
                if app_pkg:  # Fix #936: izlenen monorepo uygulamasi da #411/#916 kardes arka uc kuralindan gecer (#917 on adimlari arka uc servisiyle gelir)
                    from backend.services.sibling_backend import sibling_backend_service
                    if be_sub := sibling_backend_service(repo_dir, svc):
                        services, notes = [be_sub, *services], notes + [be_sub["note"]]
                return StackInfo(
                    framework="node",
                    is_standard=True,
                    install_command=pkg_info["install_command"],
                    run_command=run_cmd,
                    has_dockerfile=has_dockerfile,
                    detected_files=found_markers + notes,
                    services=services,
                    env_vars=detected_env_vars,
                    ai_requirements=detected_ai_reqs
                )
            # Fix #158: package.json'da calistirilabilir betik/giris yok -> komut uydurulmaz
            no_cmd_note = pkg_info.get("note") or "Fix #158: çalıştırma komutu üretilmedi."
            lib = self._node_library_marker(repo_dir, app_pkg or package_json)
            if lib and not dockerfile_serves(repo_dir):  # Fix #240: sunucu sinyalli Dockerfile yolu korunur
                return StackInfo(framework=lib[0], is_standard=True, install_command=None, run_command=None,
                                 has_dockerfile=has_dockerfile, detected_files=found_markers + [lib[1], no_cmd_note],
                                 services=[], env_vars=detected_env_vars, ai_requirements=detected_ai_reqs)
            node_no_cmd_note = no_cmd_note
            found_markers = found_markers + [no_cmd_note]

        fe_sub = self._detect_frontend_subservice(repo_dir, port) if not node_no_cmd_note else None
        if fe_sub and not fe_sub.get("run_command"):  # Fix #158
            found_markers = found_markers + ([fe_sub["note"]] if fe_sub.get("note") else [])
            node_no_cmd_note = fe_sub.get("note") or "Fix #158: çalıştırma komutu üretilmedi."
            fe_sub = None
        if fe_sub:
            from backend.services.sibling_backend import sibling_backend_service
            be_sub = sibling_backend_service(repo_dir, fe_sub)  # Fix #411
            if be_sub:
                found_markers = found_markers + [be_sub["note"]]
            return StackInfo(
                framework=fe_sub["framework"],
                is_standard=True,
                install_command=fe_sub["install_command"],
                run_command=fe_sub["run_command"],
                has_dockerfile=has_dockerfile,
                detected_files=found_markers,
                services=([be_sub] if be_sub else []) + [{**fe_sub, "enabled": True}],
                env_vars=detected_env_vars,
                ai_requirements=detected_ai_reqs
            )

        # 3. Check Static HTML / Web projects
        if (repo_dir / "index.html").exists():
            run_cmd = f"python -m http.server {port}"
            return StackInfo(
                framework="static_html",
                is_standard=True,
                install_command=None,
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint="index.html",
                detected_files=found_markers,
                services=[
                    {
                        "id": "frontend",
                        "role": "frontend",
                        "name": "Static HTML Web Server",
                        "framework": "static_html",
                        "working_dir": ".",
                        "install_command": None,
                        "run_command": run_cmd,
                        "port": port,
                        "enabled": True
                    }
                ],
                env_vars=detected_env_vars,
                ai_requirements=detected_ai_reqs
            )

        if poly_stack:  # only a Dockerfile was recognisable
            poly_stack.ai_requirements = detected_ai_reqs
            return poly_stack

        if node_no_cmd_note:  # Fix #158: Node paketi var ama calistirilabilir komut yok -> 'komut bulunamadi'
            return StackInfo(
                framework="node",
                is_standard=True,
                install_command=None,
                run_command=None,
                has_dockerfile=has_dockerfile,
                detected_files=found_markers,
                services=[],
                env_vars=detected_env_vars,
                ai_requirements=detected_ai_reqs
            )

        # 4. Unknown / Deep AI Mode
        return StackInfo(
            framework="unknown",
            is_standard=False,
            install_command=None,
            run_command=None,
            has_dockerfile=has_dockerfile,
            detected_files=found_markers,
            services=[],
            env_vars=detected_env_vars,
            ai_requirements=detected_ai_reqs
        )
