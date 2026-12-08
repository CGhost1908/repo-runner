"""Native C/C++ programs (desktop apps, CLIs, libraries): no web port, so nothing to preview.

Without this, such repos fell through to the AI planner's last resort and the user saw a
`python -m http.server` directory listing reported as a live application (TaskbarVitals).
"""
import re
from pathlib import Path
from typing import Optional

NATIVE_EXTS = {".c", ".cc", ".cpp", ".cxx"}
SOURCE_DIRS = ("", "src", "source", "app")
BUILD_FILES = ("CMakeLists.txt", "Makefile", "build.bat", "build.sh", "meson.build",
               "premake5.lua", "configure.ac", "SConstruct")
# Another ecosystem (or a Dockerfile / root page) owns the repo: let the regular detectors decide
OTHER_MARKERS = ("package.json", "pyproject.toml", "setup.py", "requirements.txt", "go.mod", "Cargo.toml",
                 "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "Dockerfile",
                 "index.html", "deno.json")
GUI_RE = re.compile(r"-mwindows|w?WinMain\b|windres|WIN32_EXECUTABLE|find_package\s*\(\s*Qt|"
                    r"#include\s*<(?:Q\w+|gtk/gtk\.h|SDL2?/SDL\.h|GLFW/glfw3\.h|wx/wx\.h|windows\.h)>")
WEB_RE = re.compile(r"#include\s*[<\"](?:httplib\.h|crow\.h|crow_all\.h|drogon/|mongoose\.h|civetweb\.h|"
                    r"boost/beast|pistache/|served/)")
MAX_FILES = 200
MAX_BYTES = 100_000


def _read(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            return fh.read(MAX_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return ""


def _native_sources(repo_dir: Path) -> list[Path]:
    found: list[Path] = []
    for sub in SOURCE_DIRS:
        base = repo_dir / sub if sub else repo_dir
        if not base.is_dir():
            continue
        found += [f for f in base.iterdir() if f.suffix.lower() in NATIVE_EXTS and f.is_file()]
        if len(found) >= MAX_FILES:
            break
    return found[:MAX_FILES]


def native_signal(repo_dir: Path) -> Optional[tuple[str, str]]:
    """(framework, reason) for a native C/C++ repo without a web server; None otherwise."""
    if any((repo_dir / m).exists() for m in OTHER_MARKERS) or list(repo_dir.glob("*.csproj")):
        return None
    builds = [b for b in BUILD_FILES if (repo_dir / b).is_file()] + [p.name for p in repo_dir.glob("*.vcxproj")]
    sources = _native_sources(repo_dir)
    if not builds or not sources:
        return None
    texts = [_read(repo_dir / b) for b in builds] + [_read(f) for f in sources]
    if any(WEB_RE.search(t) for t in texts):
        return None  # C++ HTTP server (cpp-httplib, Crow, Drogon...): not ours to rule out
    kind = "desktop" if any(GUI_RE.search(t) for t in texts) or list(repo_dir.glob("res/*.rc")) else "native"
    return kind, f"{kind}: C/C++ ({len(sources)} source files, build: {', '.join(builds[:3])})"


def native_desktop_plan(repo_dir: Path):
    """Return the desktop build/run plan for a native desktop repo, if applicable."""
    from backend.services.desktop_runner import select_desktop_plan
    return select_desktop_plan(repo_dir)


assert GUI_RE.search("g++ -municode -mwindows") and WEB_RE.search('#include "httplib.h"')
