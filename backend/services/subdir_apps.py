"""Fix #543: kokunde calistirilacak bir sey olmayan depoda arka uc ve arayuz ayri alt klasorlerdedir.

yfge/ai-video-studio (ai-pic-backend + ai-pic-frontend), TruePPM/trueppm (packages/api + packages/web),
Monamoxie/metton-app (src/api + src/frontend), davidefiocco/streamlit-fastapi-model-serving (fastapi + streamlit),
bitmakerla/estela (estela-api + estela-web). Algilayici yalniz `backend`, `frontend` gibi tam adlara bakiyordu.

Rol, klasor adinin parcasindan gelir ve her rolde TEK calistirilabilir aday olmalidir; belirsizse secim yapilmaz.
"""
import re
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from backend.services.scope import OUT_OF_SCOPE_REASONS
from backend.services.stack_info import StackInfo

BACKEND_WORDS = {"backend", "api", "server", "fastapi", "flask", "django"}
FRONTEND_WORDS = {"frontend", "web", "client", "ui", "webui", "webapp", "streamlit", "react", "vue", "angular"}
_CONTAINERS = ("packages", "apps", "services", "src", "projects")
_SKIP = {"docs", "doc", "tests", "test", "examples", "example", "samples", "demo", "e2e", "node_modules", "scripts"}
_MARKERS = ("package.json", "requirements.txt", "pyproject.toml", "manage.py", "go.mod", "Cargo.toml", "pom.xml",
            "build.gradle", "build.gradle.kts", "composer.json", "Gemfile")
FRONTEND_PORT, ALTERNATE_PORT = 5173, 3000


class SubdirApp(NamedTuple):
    role: str
    path: str
    info: StackInfo


def role_of(name: str) -> Optional[str]:
    words = set(re.split(r"[-_. ]+", name.lower()))
    backend, frontend = bool(words & BACKEND_WORDS), bool(words & FRONTEND_WORDS)
    return None if backend == frontend else "backend" if backend else "frontend"


def candidate_dirs(repo_dir: Path) -> list[Path]:
    """Kok ve bilinen toplayici klasorlerin (packages/, apps/...) altindaki, proje dosyasi olan klasorler."""
    parents = [repo_dir, *(repo_dir / c for c in _CONTAINERS if (repo_dir / c).is_dir())]
    dirs = [d for parent in parents for d in sorted(parent.iterdir()) if d.is_dir()]
    return [d for d in dirs if d.name.lower() not in _SKIP and not d.name.startswith(".")
            and any((d / m).is_file() for m in _MARKERS)]


def find_pair(repo_dir: Path, port: int, analyze: Callable[[Path, int], StackInfo]) -> Optional[list[SubdirApp]]:
    """[arka uc] ya da [arka uc, arayuz]; arka uc yoksa None (arayuz tek basina basarili sayilmaz)."""
    web_port = FRONTEND_PORT if port != FRONTEND_PORT else ALTERNATE_PORT
    found: dict[str, list[SubdirApp]] = {"backend": [], "frontend": []}
    for d in candidate_dirs(repo_dir):
        role = role_of(d.name)
        if role is None:
            continue
        info = analyze(d, port if role == "backend" else web_port)
        if info.run_command and info.framework not in OUT_OF_SCOPE_REASONS:
            found[role].append(SubdirApp(role, d.relative_to(repo_dir).as_posix(), info))
    if len(found["backend"]) != 1 or len(found["frontend"]) > 1:
        return None
    return [*found["backend"], *found["frontend"]]


def _service(app: SubdirApp, port: int) -> dict:
    """Alt projenin birincil servisi; klasor yolu depo kokune gore yazilir."""
    own = next((s for s in app.info.services or [] if s.get("run_command")), {})
    inner = own.get("working_dir") or "."
    working_dir = app.path if inner == "." else f"{app.path}/{inner}"
    name = f"{app.role.capitalize()} Service ({app.info.framework.upper()})"
    return {**own, "id": app.role, "role": app.role, "name": name, "framework": own.get("framework") or app.info.framework,
            "working_dir": working_dir, "install_command": own.get("install_command") or app.info.install_command,
            "run_command": own.get("run_command") or app.info.run_command,
            "port": own.get("port") or app.info.port or port, "enabled": True}


def subdir_stack(repo_dir: Path, port: int, info: StackInfo,
                 analyze: Callable[[Path, int], StackInfo]) -> Optional[StackInfo]:
    pair = find_pair(repo_dir, port, analyze)
    if not pair:
        return None
    web_port = FRONTEND_PORT if port != FRONTEND_PORT else ALTERNATE_PORT
    services = [_service(app, port if app.role == "backend" else web_port) for app in pair]
    if len({s["port"] for s in services}) != len(services):
        return None
    first = services[0]
    note = "Fix #543: kökte uygulama yok; alt klasörlerden seçildi: " + ", ".join(f"{a.role}={a.path}" for a in pair)
    return StackInfo(
        framework=first["framework"], is_standard=True, install_command=first["install_command"],
        run_command=first["run_command"], has_dockerfile=info.has_dockerfile, entrypoint=pair[0].info.entrypoint,
        detected_files=[*(info.detected_files or []), note], services=services, env_vars=info.env_vars,
        ai_requirements=info.ai_requirements)
