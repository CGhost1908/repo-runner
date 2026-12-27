"""Fix #805: Streamlit bileseninin (components v2) arayuzu depoda derlenmemisse uygulamadan once bir kez derlenir.

Imza: andfanilo/streamlit-echarts (fb4b9ee): `Component 'streamlit-echarts.streamlit_echarts' must be declared in pyproject.toml
with asset_dir to use file-backed js`. Bildirim vardi; gosterdigi `frontend/build` klasoru uretilmemisti.
Sinyal: bir pyproject.toml `[[tool.streamlit.component.components]]` altinda `asset_dir` verir, klasor yok ya da bos, klasorle
pyproject arasinda `build` betikli bir package.json var. Derleme `pip install .`den once kosar: paket ciktiyi icine alir (#339 yolu).
"""
import json
import tomllib
from pathlib import Path
from typing import Optional

from backend.services.stack_info import iter_repo_files, read_text_any

NOTE = "Fix #805: Streamlit bileşeninin arayüzü derlenmemiş; paket kurulumundan önce bir kez derlenir."
_INSTALLS = (("pnpm-lock.yaml", "pnpm", "pnpm install"), ("yarn.lock", "yarn", "yarn install"),
             ("package-lock.json", "npm", "npm ci"))


def _asset_dirs(pyproject: Path) -> list[Path]:
    try:
        tool = tomllib.loads(read_text_any(pyproject)).get("tool", {})
        components = tool["streamlit"]["component"]["components"]
        return [(pyproject.parent / c["asset_dir"]).resolve() for c in components if isinstance(c.get("asset_dir"), str)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def _has_build(folder: Path) -> bool:
    try:
        return bool(json.loads(read_text_any(folder / "package.json"))["scripts"]["build"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _frontend_of(assets: Path, top: Path) -> Optional[Path]:
    """Cikti klasorunden pyproject klasorune dogru ilk `build` betikli Node paketi."""
    if top != assets and top not in assets.parents:
        return None
    return next((p for p in assets.parents if (p == top or top in p.parents) and _has_build(p)), None)


def plan_build_service(repo_dir: Path) -> Optional[dict]:
    """Derlenmemis bilesen varsa derleme-yalniz servis (run_command yok); yoksa None."""
    repo = repo_dir.resolve()
    for pyproject in iter_repo_files(repo, (".toml",)):
        if pyproject.name != "pyproject.toml":
            continue
        for assets in _asset_dirs(pyproject):
            if assets.is_dir() and any(assets.iterdir()):
                continue
            frontend = _frontend_of(assets, pyproject.parent.resolve())
            if frontend is None:
                continue
            pm, install = next(((pm, cmd) for lock, pm, cmd in _INSTALLS if (frontend / lock).is_file()), ("npm", "npm install"))
            return {
                "id": "component-build", "role": "build", "name": "Streamlit component build", "framework": "node",
                "working_dir": frontend.relative_to(repo).as_posix(), "install_command": install,
                "build_command": f"{pm} run build", "run_command": None, "port": 5173, "enabled": True, "note": NOTE,
            }
    return None
