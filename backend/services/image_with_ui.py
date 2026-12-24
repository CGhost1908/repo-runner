"""Fix #562: API alt klasorde, duz HTML arayuz baska klasorde ve ikisini kokteki Dockerfile birlikte sunuyor.

Kanit (polius/FileSync, 132ac7d): yalniz `api/` icindeki uvicorn acildi, kok 404. Kok Dockerfile `COPY api`, `COPY web`
yapip nginx'i ayni imajda baslatiyor; arayuzu sunan tek sey odur. Kosullardan biri eksikse algilama degismez.
"""
import re
import shlex
from pathlib import Path, PurePosixPath
from typing import Optional

from backend.services.stack_info import StackInfo, iter_repo_files, read_text_any

_WEB_SERVER = re.compile(r"\b(?:nginx|caddy)\b", re.I)
# Arka uc sayfayi kendisi sunuyor ya da kok adresi yonlendiriyor
_SERVES_PAGES = re.compile(r"StaticFiles|HTMLResponse|FileResponse|RedirectResponse|Jinja2Templates|TemplateResponse"
                           r"|render_template|send_from_directory|express\.static|res\.(?:sendFile|render|redirect)"
                           r"|http\.FileServer|text/html")
_SOURCES = (".py", ".js", ".ts", ".mjs", ".go", ".rb", ".php", ".java", ".kt", ".rs", ".cs")


def _copied(dockerfile: str) -> set[str]:
    """Son asamaya depodan kopyalanan kaynak yollari (`COPY --from` haric)."""
    text = "\n".join(ln for ln in dockerfile.replace("\r\n", "\n").splitlines() if not ln.lstrip().startswith("#"))
    stage = re.split(r"^\s*FROM\b", text.replace("\\\n", " "), flags=re.M | re.I)[-1]
    paths: set[str] = set()
    for args in re.findall(r"^\s*(?:COPY|ADD)\s+(.+)$", stage, re.M | re.I):
        if "--from" in args or args.lstrip().startswith("["):
            continue
        try:
            words = [w for w in shlex.split(args) if not w.startswith("--")]
        except ValueError:
            continue
        paths |= {PurePosixPath(w).as_posix() for w in words[:-1]}
    return paths


def _static_ui(repo_dir: Path, rel: str) -> bool:
    folder = repo_dir / rel
    return ".." not in PurePosixPath(rel).parts and rel != "." and (folder / "index.html").is_file() \
        and not (folder / "package.json").is_file()


def prefer_image(repo_dir: Path, port: int, info: StackInfo) -> StackInfo:
    services = info.services or []
    api = PurePosixPath(str(services[0].get("working_dir") or ".")).as_posix() if len(services) == 1 else "."
    dockerfile = repo_dir / "Dockerfile"
    if api == "." or services[0].get("role") == "frontend" or not dockerfile.is_file():
        return info
    text = read_text_any(dockerfile)
    copied = _copied(text)
    ui = [rel for rel in sorted(copied - {api}) if _static_ui(repo_dir, rel)]
    if api not in copied or not ui or not _WEB_SERVER.search(text):
        return info
    if any(_SERVES_PAGES.search(read_text_any(f)) for f in iter_repo_files(repo_dir / api, _SOURCES)):
        return info
    from backend.services.polyglot import dockerfile_stack
    note = f"Fix #562: '{ui[0]}' arayüzünü yalnız kökteki Dockerfile sunuyor ('{api}' ile aynı imajda); o seçildi"
    stack: Optional[StackInfo] = dockerfile_stack(repo_dir, port, list(info.detected_files or []), note)
    return stack or info
