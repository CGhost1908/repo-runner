"""Fix #541: bilinen giris adlari disindaki Python sunucu betigi; kanit ya depodaki baslatma satiri ya da tek adaydir.

- GiovanniPasq/agentic-rag-for-dummies: README/start.sh `python project/app.py` (Gradio, bagimliliklar kokte)
- machinelearningZH/simply-simplify-language: Dockerfile `streamlit run _streamlit_app/sprache-vereinfachen.py`
- vicorio27/cozmo-companion: `python run.py --port` (kendi sunucusunu acan baslatici; FastAPI nesnesi baska dosyada)
- light-and-ray/Minimalistic-Comfy-Wrapper-WebUI: `python -m mcww.standalone` (paket ici baslatici)

Yazili komut tek basina yetmez: dosya depoda olmali ve gercekten sunucu baslatmalidir.
"""
import json
import re
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

from backend.services.console_server import _SERVES, _argparse_commands, _arguments, _parse
from backend.services.detector_langs import _ui_server_kind
from backend.services.stack_info import read_text_any

_DECLARING = ("start.sh", "run.sh", "start.bat", "run.bat", "Procfile", "Makefile", "docker-compose.yml",
              "docker-compose.yaml", "compose.yml", "compose.yaml", "Dockerfile", "README.md", "Readme.md",
              "readme.md", "README.rst")
_PATH = r"(?:\./)?((?:[\w.-]+/)*[\w.-]+\.py)\b"
_STREAMLIT = re.compile(rf"\bstreamlit\s+run\s+{_PATH}")
_PYTHON = re.compile(rf"\bpython3?(?:\.exe)?\s+{_PATH}")
_LAUNCHERS = ("run.py", "start.py", "launch.py", "launcher.py", "main.py", "app.py", "server.py")
_SKIP_DIRS = {"tests", "test", "docs", "doc", "examples", "example", "samples", "demo", "demos", "scripts", "tools",
              "notebooks", "benchmarks", "node_modules", "venv", "build", "dist"}
_EXEC_FORM = re.compile(r"\[\s*\"[^\]\n]*\]")


class PythonEntry(NamedTuple):
    command: str
    path: str
    framework: str


def _plain(text: str) -> str:
    """Satir devamlari birlestirilir; Dockerfile/compose exec bicimi (`["streamlit", "run", "x.py"]`) duz metne cevrilir."""
    def join(match: re.Match) -> str:
        try:
            return " ".join(str(v) for v in json.loads(match.group(0)))
        except ValueError:
            return match.group(0)
    return _EXEC_FORM.sub(join, text.replace("\\\r\n", " ").replace("\\\n", " "))


def declared_scripts(repo_dir: Path) -> Iterator[tuple[str, str]]:
    """Depodaki baslatma satirlarindaki ('streamlit' | 'python', dosya) ciftleri; dosya depoda ve deponun icindedir."""
    seen: set[tuple[str, str]] = set()
    for name in _DECLARING:
        source = repo_dir / name
        if not source.is_file():
            continue
        text = _plain(read_text_any(source)[:200_000])
        hits = [(m.start(), "streamlit", m.group(1)) for m in _STREAMLIT.finditer(text)]
        hits += [(m.start(), "python", m.group(1)) for m in _PYTHON.finditer(text)]
        for _, kind, rel in sorted(hits):
            if (kind, rel) in seen or ".." in rel.split("/") or not (repo_dir / rel).is_file():
                continue
            seen.add((kind, rel))
            yield kind, rel


def _launcher(repo_dir: Path, rel: str, port: int) -> Optional[PythonEntry]:
    """`--port` alan ve sunucuyu kendisi acan betik."""
    parsed = _parse(repo_dir / rel)
    if parsed is None or "__main__" not in parsed[0] or not _SERVES.search(parsed[0]):
        return None
    options = _argparse_commands(parsed[1]).get("", set())
    if "--port" not in options:
        return None
    return PythonEntry(f"python {rel}{_arguments(options, port)}", rel, "generic_python")


def _gradio(repo_dir: Path, rel: str, port: int, gradio_dep: bool) -> Optional[PythonEntry]:
    parsed = _parse(repo_dir / rel)
    if parsed is None or "__main__" not in parsed[0] or _ui_server_kind(repo_dir / rel, gradio_dep) != "gradio":
        return None
    package, _, module = rel[:-3].partition("/")
    inside = "/" not in module and re.search(rf"^\s*(?:from|import)\s+(?:\.|{re.escape(package)}\b)", parsed[0], re.M)
    target = f"-m {package}.{module}" if module and inside else rel
    return PythonEntry(f"GRADIO_SERVER_PORT={port} GRADIO_SERVER_NAME=0.0.0.0 python {target}", rel, "gradio")


def _streamlit(repo_dir: Path, rel: str, port: int) -> Optional[PythonEntry]:
    if not re.search(r"^\s*(?:import|from)\s+streamlit\b", read_text_any(repo_dir / rel), re.M):
        return None
    return PythonEntry(f"python -m streamlit run {rel} --server.port {port} --server.headless true", rel, "streamlit")


def _nested_gradio(repo_dir: Path, port: int, gradio_dep: bool) -> Optional[PythonEntry]:
    """Kok alti tek seviyede kendi sunucusunu acan TEK Gradio betigi; birden coksa secim yapilmaz."""
    dirs = [d for d in sorted(repo_dir.iterdir())
            if d.is_dir() and d.name.lower() not in _SKIP_DIRS and not d.name.startswith(".")]
    files = [f.relative_to(repo_dir).as_posix() for d in dirs for f in sorted(d.glob("*.py"))]
    found = [e for rel in files if (e := _gradio(repo_dir, rel, port, gradio_dep))]
    return found[0] if len(found) == 1 else None


def python_entry(repo_dir: Path, port: int, gradio_dep: bool) -> Optional[PythonEntry]:
    for kind, rel in declared_scripts(repo_dir):
        entry = (_streamlit(repo_dir, rel, port) if kind == "streamlit"
                 else _launcher(repo_dir, rel, port) or _gradio(repo_dir, rel, port, gradio_dep))
        if entry:
            return entry
    for name in _LAUNCHERS:
        entry = _launcher(repo_dir, name, port) if (repo_dir / name).is_file() else None
        if entry:
            return entry
    return _nested_gradio(repo_dir, port, gradio_dep)
