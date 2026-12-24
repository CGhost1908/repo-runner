"""Fix #547: uygulamayi yalniz compose servisinin kendi Dockerfile'i (kokte degil) baslatiyorsa o imaj calistirilir.

srtab/daiv: kokte Dockerfile yok; `app` servisi `docker/local/app/Dockerfile` ile kurulup `sh /home/app/docker/start-app`
calistiriyor, ayarlari `docker/local/app/config.env` dosyasinda. Veritabani ve Redis'i mevcut yan servis kurallari acar.

Guvenlik: yalniz depo icindeki klasorler baglanir; ayricalikli ya da ana makineye erisen servis (docker.sock,
privileged, cap_add, host agi, cihaz, ev klasoru) hic secilmez.
"""
import re
import shlex
import shutil
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services import sidecars
from backend.services.compose_full_env import _env_file_paths, _is_app, _load, app_services_env

_HOST_KEYS = ("privileged", "cap_add", "devices", "pid", "ipc", "security_opt", "userns_mode")
_SAFE_WORD = re.compile(r"[\w./:@%+=,-]+")
_SAFE_VALUE = re.compile(r"[^\s\"'`$\\|;&<>]+")
_PORT = re.compile(r"(?:^|:)(\d{2,5})(?:/tcp)?$")


class ComposeApp(NamedTuple):
    service: str
    install: str
    run: str


def _inside(base: Path, rel: str, root: Path) -> Optional[str]:
    """Depo kokune gore yol; depo disina cikan ya da degisken iceren yol icin None."""
    if not isinstance(rel, str) or "$" in rel or rel.startswith("~"):
        return None
    try:
        return (base / rel).resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return None


def _mounts(svc: dict, base: Path, root: Path) -> Optional[list[str]]:
    """`-v` girdileri; depo disini baglayan bir girdi varsa None (servis calistirilmaz)."""
    out = []
    for vol in svc.get("volumes") or []:
        source, target = (vol.get("source"), vol.get("target")) if isinstance(vol, dict) else (str(vol).split(":") + [""])[:2]
        if not target or not re.match(r"[./~$]", str(source or "")):  # anonim ya da adli birim: baglanmaz
            continue
        rel = _inside(base, source, root)
        if rel is None or not re.fullmatch(r"/[\w./-]+", target):
            return None
        out.append(f'-v "{(root / rel).as_posix()}:{target}"')
    return out


def _container_port(svc: dict) -> Optional[int]:
    for entry in svc.get("ports") or []:
        if isinstance(entry, dict):
            target = str(entry.get("target") or "")
            if target.isdigit():
                return int(target)
        elif m := _PORT.search(re.sub(r"\$\{[^}]*\}", "0", str(entry))):
            return int(m.group(1))
    return None


def _command(svc: dict) -> Optional[str]:
    """Servisin `command`'i; yoksa "" (imajin CMD'si). Kabuk ozelligi tasiyan komut icin None."""
    raw = svc.get("command")
    try:
        words = [str(w) for w in raw] if isinstance(raw, list) else shlex.split(raw or "")
    except ValueError:
        return None
    return " ".join(words) if all(_SAFE_WORD.fullmatch(w) for w in words) else None


def _plan(repo_dir: Path, base: Path, name: str, svc: dict, env: dict[str, str], port: int) -> Optional[ComposeApp]:
    root, build = repo_dir.resolve(), svc.get("build")
    build = build if isinstance(build, dict) else {"context": build}
    context = _inside(base, str(build.get("context") or "."), root)
    if context is None:
        return None
    dockerfile = _inside(root / context, str(build.get("dockerfile") or "Dockerfile"), root)
    mounts, command, app_port = _mounts(svc, base, root), _command(svc), _container_port(svc)
    if not dockerfile or not (root / dockerfile).is_file() or mounts is None or command is None or not app_port:
        return None
    if not all(_SAFE_WORD.fullmatch(p) for p in (context, dockerfile)):
        return None
    tag = "rr_" + re.sub(r"[^a-z0-9]", "", repo_dir.name.lower())[:30]
    values = [f"-e {k}={v}" for k, v in env.items() if re.fullmatch(r"\w+", k) and _SAFE_VALUE.fullmatch(v)]
    # Dosyalar oldugu gibi verilir (docker degeri kabuktan gecirmez): `-e` ile tasinamayan degerler de ulasir.
    files = [p.relative_to(root).as_posix() for p in _env_file_paths(svc, base, root)]
    env_files = [f"--env-file {f}" for f in files if _SAFE_WORD.fullmatch(f)]
    options = " ".join([f"--name {tag}_{port}", f"-p {port}:{app_port}", *env_files, *values, *mounts])
    target = f" --target {build['target']}" if _SAFE_WORD.fullmatch(str(build.get("target") or "")) else ""
    return ComposeApp(name, f"docker build -t {tag} -f {dockerfile}{target} {context}",
                      f"docker run --rm {options} {tag} {command}".rstrip())


def compose_app(repo_dir: Path, port: int) -> Optional[ComposeApp]:
    path = next((repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).is_file()), None)
    if path is None or not shutil.which("docker"):
        return None
    envs = app_services_env(repo_dir, path)
    apps = {n: s for n, s in _load(path).items()  # `profiles` tasiyan servis varsayilan `up` ile acilmaz
            if _is_app(s, path.parent) and _container_port(s) and not s.get("profiles")}
    if len(apps) != 1:  # birden cok yayimlanan uygulama: hangisinin arayuz oldugu bilinmez
        return None
    name, svc = next(iter(apps.items()))
    if any(svc.get(k) for k in _HOST_KEYS) or svc.get("network_mode") == "host":
        return None
    return _plan(repo_dir, path.parent, str(name), svc, envs.get(str(name), {}), port)
