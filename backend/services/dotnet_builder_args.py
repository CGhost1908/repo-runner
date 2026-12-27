"""Fix #798: `WebApplication.CreateBuilder()` argumansiz cagrilirsa uygulama komut satirindaki `--urls` secenegini hic gormez.

Kanit (OpenReservation/OpenReservation 89178f3): `CreateSlimBuilder()`; komutta `--urls http://0.0.0.0:8301` vardi, uygulama
launchSettings'teki `http://localhost:65026` adresini dinledi. Kapsayicida localhost disariya kapali oldugu icin port hic acilmadi.
Kural: boyle projede adres `ASPNETCORE_URLS` ile verilir. `dotnet run` profildeki applicationUrl'i ayni degiskene yazdigi icin profil
kapatilir; profilin kendi ortam degiskenleri (ASPNETCORE_ENVIRONMENT dahil) kapsayiciya aynen tasinir.
"""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import iter_repo_files, read_text_any

_NO_ARGS = re.compile(r"\bWebApplication\s*\.\s*Create(?:Slim|Empty)?Builder\s*\(\s*\)")
_COMMENT = re.compile(r"/\*.*?\*/|(?<!:)//[^\n]*", re.S)
_NAME = re.compile(r"[A-Za-z_]\w*")
_VALUE = re.compile(r"[\w.:/@+,-]*")  # kabuga tasinirken anlami degisebilecek deger alinmaz
_SKIP_DIRS = frozenset({"bin", "obj", "node_modules", ".git", "wwwroot"})


def _profile_env(project_dir: Path) -> dict[str, str]:
    """`dotnet run`in secerdi: commandName'i Project olan ilk profil."""
    try:
        text = (project_dir / "Properties" / "launchSettings.json").read_text(encoding="utf-8-sig", errors="replace")
        profiles = json.loads(re.sub(r"(?m)^\s*//.*$", "", text)).get("profiles") or {}
        profile = next(p for p in profiles.values() if isinstance(p, dict) and p.get("commandName") == "Project")
        found = profile.get("environmentVariables") or {}
        return {k: str(v) for k, v in found.items() if _NAME.fullmatch(k) and _VALUE.fullmatch(str(v))}
    except (OSError, ValueError, AttributeError, StopIteration):
        return {}


def container_env(project: Path, port: int) -> Optional[dict[str, str]]:
    """Profil yerine verilecek ortam; uygulama komut satirini okuyorsa None (davranis degismez)."""
    sources = (_COMMENT.sub("", read_text_any(f)) for f in iter_repo_files(project.parent, (".cs",), 500, _SKIP_DIRS))
    if not any(_NO_ARGS.search(text) for text in sources):
        return None
    return {"ASPNETCORE_ENVIRONMENT": "Development", **_profile_env(project.parent), "ASPNETCORE_URLS": f"http://0.0.0.0:{port}"}
