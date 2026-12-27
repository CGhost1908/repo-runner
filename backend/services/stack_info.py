"""Detector sonucu ve dosya yardimcilari: mixin modulleri dongusel import olmadan kullanir."""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional, List

@dataclass
class StackInfo:
    framework: str
    is_standard: bool
    install_command: Optional[str]
    run_command: Optional[str]
    has_dockerfile: bool
    entrypoint: Optional[str] = None
    detected_files: List[str] = field(default_factory=list)
    services: List[dict] = field(default_factory=list)
    env_vars: List[dict] = field(default_factory=list)
    ai_requirements: Optional[dict] = None
    port: Optional[int] = None  # Fix #166: kodda sabit port varsa servis portu budur

PY_SERVICE_DIRS = (".", "backend", "server", "api", "app", "src", "service")
PY_PROJECT_FILES = ("pyproject.toml", "setup.py", "Pipfile")

# Fix #106: Ortak dizin budama kumesi ('env' mesru kaynak klasoru olabilecegi icin haric tutulur).
REPO_SKIP_DIRS: frozenset[str] = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
    "target", "vendor", "bin", "obj", "site-packages", ".next", ".nuxt",
    "coverage", "tests", "docs",
})


def iter_repo_files(
    repo_dir: Path,
    exts: tuple[str, ...],
    max_files: Optional[int] = None,
    skip_dirs: frozenset[str] = REPO_SKIP_DIRS,
) -> Iterator[Path]:
    """Yield repo files matching `exts` using top-down pruned `os.walk` in deterministic order."""
    if max_files is not None and max_files <= 0:
        return
    exts_lower = tuple(e.lower() if e.startswith(".") else f".{e.lower()}" for e in exts)
    if not exts_lower:
        return
    skip_lower = frozenset(s.lower() for s in skip_dirs)
    count = 0
    for root, dirs, files in os.walk(repo_dir, topdown=True, followlinks=False, onerror=lambda _e: None):
        dirs[:] = sorted(
            d for d in dirs
            if d.lower() not in skip_lower and not (d.startswith(".") and d.lower() != ".github")
        )
        files.sort()
        root_path = Path(root)
        for fname in files:
            if fname.lower().endswith(exts_lower):
                yield root_path / fname
                count += 1
                if max_files is not None and count >= max_files:
                    return


def read_text_any(path: Path) -> str:
    """Text with BOM sniffing: Windows `pip freeze > requirements.txt` in PowerShell writes UTF-16."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8-sig", errors="ignore")


_PURPOSE_QUALIFIERS = frozenset({"dev", "develop", "development", "test", "tests", "testing", "doc", "docs", "lint", "ci",
                                 "typing", "style", "tox", "local"})
_PROJECT_DEP_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "Pipfile")


def _is_purpose_requirements(d: Path, name: str) -> bool:
    """Fix #246: `requirements-dev.txt` gibi amaca ozgu dosya yazim hatasi degildir (bulanik eslesme yalniz yazim
    hatasi icindir) ve uygulamanin bagimliliklarini tasimaz. Proje ayrica pyproject/setup/Pipfile ile bagimlilik
    bildiriyorsa dosya gormezden gelinir; baska bildirim yoksa eski davranis korunur."""
    parts = [p for p in re.split(r"[-_.\s]+", name.lower().removesuffix(".txt")) if p]
    if not parts or not (set(parts[1:]) & _PURPOSE_QUALIFIERS):
        return False
    # Fix #549: baska ekosistemin deposunda da `requirements-docs.txt` uygulama bagimliligi degildir (AliRizaAynaci/gorl)
    return any((d / f).is_file() for f in (*_PROJECT_DEP_FILES, *_OTHER_ECOSYSTEM_MARKERS))


def find_requirements(d: Path) -> Optional[str]:
    """requirements file name in d: exact, a typo of it (reqiurements.txt), or requirements/<base|prod>.txt."""
    import difflib
    if (d / "requirements.txt").exists():
        return "requirements.txt"
    txts = [f.name for f in d.glob("*.txt")] if d.is_dir() else []
    close = difflib.get_close_matches("requirements.txt", txts, n=1, cutoff=0.8)
    if close and not _is_purpose_requirements(d, close[0]):
        return close[0]
    for name in ("base.txt", "prod.txt", "production.txt", "common.txt"):
        if (d / "requirements" / name).exists():
            return f"requirements/{name}"
    return None


_OTHER_ECOSYSTEM_MARKERS = ("go.mod", "Cargo.toml", "package.json", "pom.xml", "build.gradle", "build.gradle.kts",
                            "Gemfile", "composer.json", "deno.json", "deno.jsonc")
_ROOT_PY_ENTRY_FILES = ("setup.py", "Pipfile", "manage.py", "main.py", "app.py", "wsgi.py", "asgi.py")
_TOOLING_EXACT = frozenset(("pre-commit", "black", "ruff", "isort", "mypy", "pylint", "tox", "nox", "coverage",
                            "maturin", "codespell", "yamllint", "bump2version", "bumpversion", "twine", "wheel",
                            "setuptools", "pip-tools"))
_TOOLING_PREFIXES = ("mkdocs", "sphinx", "flake8", "pytest")
FIX86_NOTE_PREFIX = "Fix #86: kök requirements.txt yalnız geliştirme/doküman aracı"


def _requirement_names(text: str) -> Optional[List[str]]:
    """Package names of a requirements file (comments/-r/-e/options skipped, version/extras/markers stripped).
    None when a line cannot be reduced to a plain name (URL, path ...) -> caller must play safe."""
    import re
    names = []
    for line in text.splitlines():
        line = line.split(" #", 1)[0].split("\t#", 1)[0].strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([<>=!~;@]|$)", line)
        if not m:
            return None
        names.append(m.group(1).lower().replace("_", "-").replace(".", "-"))
    return names


def _is_tooling_package(name: str) -> bool:
    return name in _TOOLING_EXACT or name.startswith(_TOOLING_PREFIXES)


def _root_python_is_tooling_only(repo_dir: Path) -> Optional[str]:
    """Fix #86: root Python markers that only carry dev/docs tools next to another ecosystem.
    Returns the comma-joined tool list ("" when none) if the root must NOT count as a Python service, else None.
    Any doubt (unknown package, unparsable pyproject, Python entry file) -> None (old behaviour)."""
    import tomllib
    try:
        if not repo_dir.is_dir():
            return None
        if not (any((repo_dir / m).is_file() for m in _OTHER_ECOSYSTEM_MARKERS)
                or any(repo_dir.glob("*.csproj")) or any(repo_dir.glob("*.sln"))):
            return None
        if any((repo_dir / f).exists() for f in _ROOT_PY_ENTRY_FILES):
            return None
        pyproject = repo_dir / "pyproject.toml"
        if pyproject.exists():
            try:
                data = tomllib.loads(read_text_any(pyproject))
            except (tomllib.TOMLDecodeError, ValueError):
                return None
            if "project" in data or "build-system" in data or "poetry" in (data.get("tool") or {}):
                return None
        req = find_requirements(repo_dir)
        names: List[str] = []
        if req:
            parsed = _requirement_names(read_text_any(repo_dir / req))
            if parsed is None or not all(_is_tooling_package(n) for n in parsed):
                return None
            names = parsed
        return ", ".join(dict.fromkeys(names))
    except OSError:
        return None


def fix86_root_note(repo_dir: Path) -> Optional[str]:
    """detected_files note when the root had Python markers but was skipped by Fix #86."""
    has_marker = find_requirements(repo_dir) or any((repo_dir / f).exists() for f in PY_PROJECT_FILES)
    tools = _root_python_is_tooling_only(repo_dir) if has_marker else None
    if tools is None:
        return None
    return f"{FIX86_NOTE_PREFIX} ({tools or 'paket yok'}); Python servisi sayılmadı"


def find_python_service_dir(repo_dir: Path) -> Optional[str]:
    for sub in PY_SERVICE_DIRS:
        d = repo_dir / sub
        if d.is_dir() and (find_requirements(d) or any((d / f).exists() for f in PY_PROJECT_FILES)):
            if sub == "." and _root_python_is_tooling_only(repo_dir) is not None:
                continue  # Fix #86
            return sub
    return None


_DOCKER_SERVER_CMD_RE = re.compile(
    r"(?:serve|server|start|listen|http|uvicorn|gunicorn|hypercorn|nginx|httpd|apache|php-fpm|caddy|puma|unicorn|rails"
    r"|npm|yarn|pnpm|node|deno|bun|java|dotnet|streamlit|flask|django|gradio|python|ruby|php)", re.I)


_EXAMPLE_DIRS = frozenset({"example", "examples", "demo", "demos", "sample", "samples"})
_SERVE_DOC = re.compile(r"manage\.py\s+(?:run|serve)\w*", re.IGNORECASE)
_NOT_EXAMPLE_PARTS = frozenset({"tests", "test", "node_modules", "docs"})


def runnable_example_project(repo_dir: Path) -> Optional[str]:
    """Fix #823 (dj-bolt/django-bolt): `example/` gibi bir dizinde, kendi README'sinde sunucu komutu (`manage.py runserver`,
    `runbolt`) belgelenen Django projesi; dizinin goreli yolu ya da None. Yalniz test dizinindeki `manage.py` sayilmaz."""
    managers = [m for pattern in ("*/manage.py", "*/*/manage.py", "*/*/*/manage.py") for m in sorted(repo_dir.glob(pattern))]
    for manage in managers:
        rel = manage.relative_to(repo_dir).parts[:-1]
        if rel[-1].lower() not in _EXAMPLE_DIRS or any(p.lower() in _NOT_EXAMPLE_PARTS for p in rel):
            continue
        if any(_SERVE_DOC.search(read_text_any(readme)) for readme in manage.parent.glob("README*") if readme.is_file()):
            return "/".join(rel)
    return None


def dockerfile_serves(repo_dir: Path) -> bool:
    """Fix #240: Dockerfile bir sunucu sinyali tasiyor mu? EXPOSE varsa ya da son CMD/ENTRYPOINT sunucu/calistirici
    sozcugu iceriyorsa True. EXPOSE'suz ve CMD'siz (yalniz test/lint/derleme asamali) ya da ENTRYPOINT'i tek basina bir
    CLI ikilisi olan Dockerfile False: boyle Dockerfile kutuphane/CLI kararini engellemez (crazy-max/echo-ipfilter,
    vivliostyle/vivliostyle-cli). Dockerfile yoksa False."""
    df = repo_dir / "Dockerfile"
    if not df.is_file():
        return False
    try:
        text = read_text_any(df)[:100_000]
    except OSError:
        return True  # okunamayan Dockerfile eskisi gibi sunucu sayilir
    last = ""
    for line in text.replace("\r\n", "\n").replace("\\\n", " ").splitlines():  # Fix #542: CRLF satir devami
        st = line.strip()
        if re.match(r"^EXPOSE\b", st, re.I):
            return True
        m = re.match(r"^(?:CMD|ENTRYPOINT)\s+(.+)$", st, re.I)
        if m:
            last = m.group(1)
    return bool(last and _DOCKER_SERVER_CMD_RE.search(last))
