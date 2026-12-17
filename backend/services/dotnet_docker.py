"""Fix #135: gereken .NET SDK ana surumu kurulu degilse servis resmi SDK imajinda calistirilir.

OpenReservation/OpenReservation (global.json 11.0.100) ve umbraco-community/Our-Umbraco-TagHelpers (net11.0):
makinede en yeni SDK 10 oldugu icin NETSDK1045 / "Install the [11.0.100] .NET SDK" ile dustu. Ayni ana surumun
daha yeni ozellik bandi (baotoq/micro-commerce: 10.0.400) bu kurala girmez; imajin bandi da tutmayabilir.
"""
import re
import shutil
import subprocess
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Optional

from backend.services.stack_info import StackInfo, iter_repo_files, read_text_any

SDK_IMAGE = "mcr.microsoft.com/dotnet/sdk:{major}.0"
_TFM = re.compile(r"<TargetFrameworks?>([^<]+)</TargetFrameworks?>", re.IGNORECASE)
_NET_MAJOR = re.compile(r"\bnet(\d+)\.0\b")
_RUN = re.compile(r'^dotnet run --project "([^"]+)"')


@lru_cache(maxsize=1)
def installed_sdk_majors() -> tuple[int, ...]:
    exe = shutil.which("dotnet")
    if not exe:
        return ()
    try:
        out = subprocess.run([exe, "--list-sdks"], capture_output=True, text=True, timeout=20,
                             stdin=subprocess.DEVNULL, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    return tuple(sorted({int(m) for m in re.findall(r"^(\d+)\.\d+\.\d+", out, re.MULTILINE)}))


def required_sdk_major(repo_dir: Path) -> Optional[int]:
    """global.json sdk.version ana surumu; yoksa .csproj/.fsproj TargetFramework(s) icindeki en buyuk netN.0."""
    gj = repo_dir / "global.json"
    if gj.is_file():
        m = re.search(r'"version"\s*:\s*"(\d+)\.', read_text_any(gj))
        if m:
            return int(m.group(1))
    majors = [int(n) for f in iter_repo_files(repo_dir, (".csproj", ".fsproj"), max_files=200)
              for tfm in _TFM.findall(read_text_any(f)) for n in _NET_MAJOR.findall(tfm)]
    return max(majors) if majors else None


def maybe_containerize(info: StackInfo, repo_dir: Path) -> StackInfo:
    if info.framework != "dotnet" or not shutil.which("docker"):
        return info
    need = required_sdk_major(repo_dir)
    have = installed_sdk_majors()
    if need is None or (have and need <= max(have)):
        return info
    from backend.services.polyglot import _containerize
    image = SDK_IMAGE.format(major=need)
    services = []
    for svc in info.services or []:
        m = _RUN.match(svc.get("run_command") or "")
        port = svc.get("port")
        if not m or not port:
            return info  # beklenmeyen bicim: dokunma
        cmd = f"dotnet run --project {m.group(1)} --urls http://0.0.0.0:{port}"
        services.append({**svc, "framework": "dotnet_docker", "install_command": None,
                         "run_command": _containerize(repo_dir, port, image, None, cmd, app_port=port)})
    if not services:
        return info
    note = (f"Fix #135: .NET {need} SDK gerekiyor, kurulu en yeni ana sürüm "
            f"{max(have) if have else 'yok'}; resmî SDK imajı ({image}) kullanıldı")
    primary = services[0]
    return replace(info, framework="dotnet_docker", install_command=None, run_command=primary["run_command"],
                   entrypoint=None, services=services, detected_files=list(info.detected_files or []) + [note])
