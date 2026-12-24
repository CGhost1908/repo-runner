"""Fix #576: uygulama ayarin ic adini soyluyor, ortam degiskeni on ekli.

Kanit: gramps-project/gramps-web-api 4c206d0 `ValueError: TREE must be specified`; Flask `from_prefixed_env(prefix="GRAMPSWEB")`
okur, deger `.devcontainer/docker-compose.yml`de `GRAMPSWEB_TREE: "*"`. Ad tek sozcuk oldugundan #466 onu ad saymiyordu.
Kural: <ONEK>_<AD> ayni dosyada en az MIN_SIBLINGS baska <ONEK>_ ayariyla duruyorsa ve tek ise degeri verilir; uydurma yok.
"""
import re
from pathlib import Path
from typing import Optional

import yaml

from backend.services import path_guard, sidecars

MIN_SIBLINGS = 3
_REQUIRED = re.compile(r"^(?:[\w.]*(?:Error|Exception): )?([A-Z][A-Z0-9_]+) (?:must be (?:specified|set|provided|configured)|"
                       r"is (?:required|missing|not (?:set|specified|configured)))\b")
_COMPOSE = re.compile(r"^(?:docker-)?compose[\w.-]*\.ya?ml$")


def required_settings(lines) -> list[str]:
    return list(dict.fromkeys(m.group(1) for x in lines if (m := _REQUIRED.match(str(x).strip()))))


def _compose_envs(repo_dir: Path) -> list[tuple[str, dict[str, str]]]:
    out = []
    for folder in (repo_dir, repo_dir / ".devcontainer"):
        for path in sorted(p for p in folder.iterdir() if _COMPOSE.match(p.name)) if folder.is_dir() else []:
            if not path_guard.is_inside(repo_dir, path):
                continue
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore"))
            except (yaml.YAMLError, OSError):
                continue
            services = data.get("services") if isinstance(data, dict) else None
            for svc in services.values() if isinstance(services, dict) else []:
                if isinstance(svc, dict):
                    out.append((path.relative_to(repo_dir).as_posix(), _env(svc.get("environment"))))
    return out


def _env(raw) -> dict[str, str]:
    if isinstance(raw, list):
        raw = dict(str(x).split("=", 1) for x in raw if "=" in str(x))
    return {str(k): str(v) for k, v in raw.items() if v is not None} if isinstance(raw, dict) else {}


def find(lines, repo_dir: Path, env_files: list[Path], usable, skip) -> Optional[tuple[dict[str, str], str]]:
    """({on ekli ad: deger}, kaynak) ya da None. `usable(deger)` ve `skip(ad)` cagiranin kurallaridir."""
    sources = [(f.relative_to(repo_dir).as_posix(), sidecars.read_dotenv(f)) for f in env_files]
    for name in required_settings(lines):
        for source, env in [*sources, *_compose_envs(repo_dir)]:
            keys = [k for k in env if re.fullmatch(rf"[A-Z][A-Z0-9]*_{re.escape(name)}", k) and not skip(k) and usable(env[k])
                    and sum(o.startswith(k[:-len(name)]) for o in env) > MIN_SIBLINGS]
            if len(keys) == 1:
                return {keys[0]: env[keys[0]]}, source
    return None
