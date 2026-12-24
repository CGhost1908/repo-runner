"""Compose uygulama servislerinin TUM ortam degerleri (`env_file` + `environment`), servis servis.

`sidecars.compose_app_env` yalniz baglanti gorunumlu anahtarlari verir (Fix #237); bu modul ayni dosyalari okuyup
butun anahtarlari dondurur. Yalniz repo icindeki dosyalar okunur; cozulemeyen `${DEGER}` atlanir, hicbir sey uydurulmaz.
"""
from pathlib import Path
from typing import Optional

import yaml

from backend.services import sidecars


def _load(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore"))
    except (yaml.YAMLError, OSError):
        return {}
    services = data.get("services") if isinstance(data, dict) else None
    return services if isinstance(services, dict) else {}


def _pairs(raw) -> dict[str, Optional[str]]:
    if isinstance(raw, dict):
        return {str(k): None if v is None else str(v).lower() if isinstance(v, bool) else str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        return {str(e).split("=", 1)[0].strip(): str(e).split("=", 1)[1] for e in raw if "=" in str(e)}
    return {}


def _env_file_paths(svc: dict, base: Path, root: Path) -> list[Path]:
    """Repo icindeki `env_file` girdileri; dosya yoksa yanindaki ayni adli ornek (`.env` -> `.env.example`)."""
    raw = svc.get("env_file")
    entries = [raw] if isinstance(raw, (str, dict)) else raw if isinstance(raw, list) else []
    out = []
    for entry in entries:
        rel = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(rel, str) or "$" in rel:
            continue
        try:
            path = (base / rel).resolve()
            path.relative_to(root)
        except (OSError, ValueError):
            continue
        found = next((p for p in (path, *(path.with_name(path.name + s) for s in (".example", ".sample", ".template", ".dist")))
                      if p.is_file()), None)
        if found:
            out.append(found)
    return out


def _is_app(svc, base: Path) -> bool:
    if not isinstance(svc, dict) or sidecars.is_test_only_profile(svc):
        return False
    image = sidecars.service_image(svc, base)
    if image and sidecars._is_infra_image(sidecars._image_base(image)):
        return False
    return "build" in svc


def app_services_env(repo_dir: Path, compose: Optional[Path] = None) -> dict[str, dict[str, str]]:
    """{servis adi: {ANAHTAR: deger}} - repodan derlenen servisler; `environment`, `env_file`'i ezer (compose kurali)."""
    path = compose or next((repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).exists()),
                           None) or sidecars.dev_compose(repo_dir)
    if path is None:
        return {}
    variables, root = sidecars.compose_variables(repo_dir), repo_dir.resolve()
    out: dict[str, dict[str, str]] = {}
    for name, svc in _load(path).items():
        if not _is_app(svc, path.parent):
            continue
        env: dict[str, str] = {}
        for f in _env_file_paths(svc, path.parent, root):
            env.update({k: v for k, v in sidecars.read_dotenv(f).items() if v != ""})
        for key, val in _pairs(svc.get("environment")).items():
            resolved = sidecars.resolve_vars(val, variables) if val is not None else None
            if resolved:
                env[key] = resolved
        if env:
            out[str(name)] = env
    return out
