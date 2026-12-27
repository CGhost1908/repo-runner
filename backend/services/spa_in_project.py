"""Fix #560: ASP.NET projesinin icindeki SPA derlenmemis -> `wwwroot` bos, kok adres 404.

Kanit (damienbod/AngularWebpackVisualStudio): `package.json` .csproj ile ayni klasorde, `build` = webpack ciktiyi
`wwwroot/`a yazar; biz yalniz `dotnet run` yaptik. Derleme sunucu ayaktayken yapilir (statik dosyalar diskten okunur),
basarisiz olursa arka ucun basarisi bozulmaz. Eski Node isteyen derleme `node:<surum>` konteynerinde kosar.
"""
import json
import re
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services.stack_info import iter_repo_files, read_text_any

_CSPROJ_RUNS_NPM = re.compile(r"<Exec\b[^>]*\b(?:npm|yarn|pnpm)\b|<SpaRoot>", re.I)


class SpaBuild(NamedTuple):
    path: Path
    rel: str
    commands: tuple[str, ...]


def find(repo_dir: Path, run_command: str) -> Optional[Path]:
    """Calisan .csproj'un klasoru: package.json `build` betigi var, wwwroot'ta sayfa yok."""
    match = re.search(r"--project\s+\"?([^\s\"]+\.csproj)", run_command or "")
    projects = [repo_dir / match.group(1)] if match else [p for p in iter_repo_files(repo_dir, (".csproj",))
                                                           if (p.parent / "package.json").is_file()]
    if len(projects) != 1 or not projects[0].is_file():
        return None
    folder = projects[0].parent
    package = folder / "package.json"
    if not package.is_file() or not (folder / "wwwroot").is_dir() or any((folder / "wwwroot").glob("*.html")):
        return None
    try:
        scripts = json.loads(read_text_any(package)).get("scripts") or {}
    except (ValueError, AttributeError):
        return None
    return folder if "build" in scripts and not _CSPROJ_RUNS_NPM.search(read_text_any(projects[0])) else None


def _package_manager(folder: Path) -> str:
    return "pnpm" if (folder / "pnpm-lock.yaml").is_file() else "yarn" if (folder / "yarn.lock").is_file() else "npm"


def plan(repo_dir: Path, run_command: str, commit_date: Optional[str]) -> Optional[SpaBuild]:
    folder = find(repo_dir, run_command)
    if folder is None:
        return None
    from backend.services.node_pm import (CONTAINERIZE_BEHIND_MAJORS, native_node_major, node_image_tag,
                                          node_sass_container_major, npm_peer_retry, required_node_major)
    pm = _package_manager(folder)
    commands = (f"{pm} install", f"{pm} run build")
    rel = folder.resolve().relative_to(repo_dir.resolve()).as_posix()
    need, native = required_node_major(folder, commit_date), native_node_major()
    sass = node_sass_container_major(folder, native)  # Fix #892: node-sass 5 icin Node 16 hazir ikilisi yok, derleme duser
    if sass:
        need = min(need or sass, sass)
    if need and (sass or native is None or native - need >= CONTAINERIZE_BEHIND_MAJORS):
        # node_modules konteynerde kalir: Windows ikilileriyle karismaz, yavas baglama noktasina yazilmaz
        workdir = "/app" if rel == "." else f"/app/{rel}"
        commands = (npm_peer_retry(commands[0]), commands[1])  # Fix #774
        commands = (f'docker run --rm -v "{repo_dir.resolve().as_posix()}:/app" -v {workdir}/node_modules -w {workdir} '
                    f'node:{node_image_tag(folder, need)} sh -c "{" && ".join(commands)}"',)
    return SpaBuild(folder, rel, commands)
