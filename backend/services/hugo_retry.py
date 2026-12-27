"""Fix #251: Hugo, tema modulu indirildikten sonra `is not compatible with this Hugo version: Min X` uyarisi verip
dusuyorsa AYNI siteyi X surumune uyan imajda bir kez yeniden dener.

Neden gunluk imzasi, plan zamani okuma degil: modulun `hugoVersion.min` degeri yalniz modul indirildikten sonra
bilinir; plan aninda ana makinede Go modul onbellegi (GOMODCACHE) olmayabilir ve olsa da makineye gore degisir
(belirsiz). Hugo'nun kendi uyarisi ise indirilen modulden gelen kesin degerdir (`hugo mod graph` ile ayni kaynak).
Ust sinir 1 yeniden deneme (`run[RETRY_KEY]`); surum etiketi yoksa ya da kosan imaj zaten yeterliyse yeniden denenmez.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import polyglot

RETRY_KEY = "hugo_retry"
_MIN_RE = re.compile(r"is not compatible with this Hugo version:\s*Min\s+v?(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)
_IMAGE_RE = re.compile(r"(?:hugomods/hugo|ghcr\.io/gohugoio/hugo):\S+")
_TAG_VERSION = re.compile(r"v?(\d+\.\d+\.\d+)$")


def hugo_min_from_log(lines) -> Optional[str]:
    """Gunlukte gecen en yuksek `Min X` degeri (modul uyari imzasi); yoksa None."""
    found = [m.group(1) for line in lines for m in [_MIN_RE.search(str(line))] if m]
    return max(found, key=polyglot._hugo_ver) if found else None


def _running_version(command: str) -> tuple:
    m = _IMAGE_RE.search(command or "")
    if not m:
        return polyglot.HUGO_LATEST_TAG
    tag = m.group(0).split(":", 1)[1].removeprefix("exts-")
    v = _TAG_VERSION.fullmatch(tag)
    return polyglot._hugo_ver(v.group(1)) if v else polyglot.HUGO_LATEST_TAG  # 'exts' = en son hugomods etiketi


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[tuple[dict, str]]:
    """Tek yeniden deneme karari -> (yeni servis, min surum). Donerse `run[RETRY_KEY]` yazilir; donmezse hicbir sey degismez."""
    if run.get(RETRY_KEY) or svc.get("framework") != "hugo_docker" or not svc.get("run_command"):
        return None
    need = hugo_min_from_log(lines)
    if not need or _running_version(svc["run_command"]) >= (polyglot._hugo_ver(need) + (0, 0))[:3]:
        return None
    image = polyglot._hugo_tag(need) or polyglot._hugo_ghcr_tag(need)
    if not image or image in svc["run_command"]:
        return None
    plan = polyglot._plan(repo_dir, svc["port"])
    if not plan or plan.get("framework") != "hugo" or not plan.get("run"):
        return None
    cmd = polyglot._containerize(repo_dir, svc["port"], image, plan.get("install"), plan["run"], (),
                                 app_port=plan.get("health_port"), pre=plan.get("docker_pre") or "",
                                 volumes=tuple(plan.get("volumes") or ()))
    run[RETRY_KEY] = need
    return {**svc, "install_command": None, "run_command": cmd}, need
