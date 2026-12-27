"""Fix #496: on yuz, deponun compose'unda `build:` ile tanimli kendi arka ucuna baglaniyor -> o arka uc pod'da derlenip calisir.

Imza (klinux/gocdnext): `web` (Next.js) yerel calisiyor, `connect ECONNREFUSED 127.0.0.1:8153`, GET / HTTP 500; compose'ta
`server` servisi (server/Dockerfile, 8153:8153) ve `web.depends_on: [server]`. Ayni bicim euanwm/OpenWeightlifting'de:
`client` -> `API=http://backend:8080`, `backend` servisi ./backend/Dockerfile.
Kural: calistirilan klasorde package.json var ve compose'taki TAM BIR `build:` servisinin baglami o klasor; o servisin
`depends_on`/ortam/derleme degiskeni baska bir `build:` servisini gosteriyor; o servisin Dockerfile'i depo icinde, portu belli.
Guvenlik: docker.sock ya da depo disi klasor isteyen, privileged/ana makine agi/ek yetki kullanan servis HIC baslatilmaz;
klasor baglanmaz (yalniz depo dosyalari kopyalanir), portlar yalniz 127.0.0.1'e yayimlanir. Kendisi de baska bir `build:`
servisine bagimli arka uc baslatilmaz.
"""
import re
from pathlib import Path
from typing import Optional

import yaml

from backend.services import compose_details

_FORBIDDEN = ("privileged", "cap_add", "devices", "pid", "ipc", "network_mode", "userns_mode", "security_opt", "volumes_from")
_PORT = re.compile(r"^\d{2,5}$")


def _load(target_dir: Path) -> tuple[Optional[Path], dict]:
    from backend.services.sidecars import COMPOSE_FILES
    path = next((target_dir / f for f in COMPOSE_FILES if (target_dir / f).is_file()), None)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) if path else None
    except (OSError, yaml.YAMLError):
        data = None
    services = data.get("services") if isinstance(data, dict) else None
    return path, {str(k): v for k, v in services.items() if isinstance(v, dict)} if isinstance(services, dict) else {}


def _build(target_dir: Path, svc: dict) -> Optional[dict]:
    """{context, dockerfile} depo icindeyse; degilse None."""
    build = svc.get("build")
    if build is None:
        return None
    spec = build if isinstance(build, dict) else {"context": build}
    root = target_dir.resolve()
    context = (root / str(spec.get("context") or ".")).resolve()
    dockerfile = (context / str(spec.get("dockerfile") or "Dockerfile")).resolve()
    if not (context.is_relative_to(root) and dockerfile.is_relative_to(root) and dockerfile.is_file()):
        return None
    found = {"context": str(context), "dockerfile": str(dockerfile)}
    return {**found, "target": str(spec["target"])} if spec.get("target") else found


def _mapping(raw, variables: dict[str, str]) -> dict[str, str]:
    from backend.services.sidecars import resolve_vars
    pairs = raw.items() if isinstance(raw, dict) else (str(e).split("=", 1) for e in raw if "=" in str(e)) if isinstance(raw, list) else ()
    return {str(k): r.replace("$$", "$") for k, v in pairs if v is not None and (r := resolve_vars(str(v), variables)) is not None}


def _depends(svc: dict) -> list[str]:
    deps = svc.get("depends_on")
    return [str(d) for d in deps] if isinstance(deps, (list, dict)) else []


def _safe(svc: dict) -> bool:
    if any(svc.get(k) for k in _FORBIDDEN):
        return False
    for volume in svc.get("volumes") or []:
        source = str(volume.get("source", "")) if isinstance(volume, dict) else str(volume).split(":", 1)[0]
        if source.startswith(("/", "~", "..", "$")) and (isinstance(volume, dict) or ":" in str(volume)) or "docker.sock" in str(volume):
            return False
    return True


def _ports(svc: dict, variables: dict[str, str]) -> list[tuple[int, int]]:
    from backend.services.sidecars import _port_pair, _resolved_port
    pairs = [p for e in svc.get("ports") or [] if (p := _port_pair(_resolved_port(e, variables)))]
    return pairs or [(int(e), int(e)) for e in map(str, svc.get("expose") or []) if _PORT.match(e)]


def _client_env(values: dict[str, str], name: str, ports: list[tuple[int, int]]) -> dict[str, str]:
    """On yuzun `http://<servis>:port` / `http://localhost:port` ayarlari, 127.0.0.1 uzerinden."""
    host = re.compile(rf"^(https?://)(?:{re.escape(name)}|localhost|127\.0\.0\.1):(\d+)(/.*)?$")
    known = {p for pair in ports for p in pair}
    return {k: f"{m.group(1)}127.0.0.1:{m.group(2)}{m.group(3) or ''}" for k, v in values.items()
            if (m := host.match(v)) and int(m.group(2)) in known}


def services(svc_dir: Path, target_dir: Path) -> list[dict]:
    """`sidecars.start_pod` bicimindeki eslik servisi girdileri (`companion: True`); kosul yoksa []."""
    from backend.services.sidecars import compose_variables
    here = svc_dir.resolve()
    if here == target_dir.resolve() or not (svc_dir / "package.json").is_file():
        return []
    path, declared = _load(target_dir)
    builds = {n: b for n, s in declared.items() if (b := _build(target_dir, s))}
    fronts = [n for n, b in builds.items() if Path(b["context"]) == here or Path(b["dockerfile"]).parent == here]
    if path is None or len(fronts) != 1:
        return []
    front, variables = declared[fronts[0]], compose_variables(target_dir)
    build_args = front["build"].get("args") if isinstance(front["build"], dict) else None
    values = {**_mapping(build_args, variables), **_mapping(front.get("environment"), variables)}
    out = []
    for name, build in builds.items():
        svc = declared[name]
        linked = name in _depends(front) or any(re.match(rf"https?://{re.escape(name)}[:/]", v) for v in values.values())
        ports = _ports(svc, variables)
        if name == fronts[0] or not linked or not ports or not _safe(svc) or any(d in builds for d in _depends(svc)):
            continue
        entrypoint = compose_details.words(svc.get("entrypoint"), variables)
        entry = {"name": name, "image": f"{name} (Dockerfile)", "build": build, "companion": True, "auth_defaults": [],
                 "env": [f"{k}={v}" for k, v in _mapping(svc.get("environment"), variables).items()],
                 "command": entrypoint[1:] + compose_details.words(svc.get("command"), variables),
                 "ports": [h for h, _ in ports], "port_pairs": ports,
                 "app_env": _client_env(values, name, ports), "native_env": True}
        if entrypoint:
            entry["entrypoint"] = entrypoint[0]
        if files := compose_details.repo_files(target_dir, path.parent, svc, variables):
            entry["files"] = files
        out.append(entry)
    return out
