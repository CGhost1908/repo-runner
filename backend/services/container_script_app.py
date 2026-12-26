"""Fix #874: kok betik `bash <dosya>.sh` ve o betik `docker compose` istiyorsa, kapsayicida uye uygulama dogrudan acilir.

Imza: next-moe/nextmoe-infra 62aa2dd.log:244-254 (Windows'ta `dev-doctor` MINGW'i reddetti, #228 yeniden denemesi basladi),
:384-394 (kapsayicida ayni `bash scripts/dev.sh`: `docker not on PATH`, `docker compose v2 plugin missing`, `docker daemon not
reachable`). #864 (script_compose.py) yalniz package.json zincirindeki `docker compose` adimlarini gorur; `bash scripts/dev.sh`
bir dosyaya gittigi icin kabuk takliti hic konmadi. Docker soketi kapsayiciya BAGLANMAZ.
Kural (hepsi birden): kapsayiciya tasinan komut `pnpm [run] <betik>` ve o betik `bash|sh <dosya>.sh` (depo icinde) ve dosyada
yorum olmayan bir `docker compose` cagrisi var ve calisma alani bir uye uygulama paketi veriyor (`workspace_app_package`) ve o
paketin ayni adli betigi var. Cikti: `pnpm --filter <paket> run <betik> <kalan arguman>`. Altyapi (compose'taki redis vb.) zaten
Runner yan servisi olarak pod'da verilir. Hicbiri degilse None: komut birebir ayni. Repo adi ya da yol koda gomulu degildir.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_SCRIPT = re.compile(r"^pnpm\s+(?:run\s+)?([\w:.-]+)((?:\s+.*)?)$")
_BASH = re.compile(r"^(?:bash|sh)\s+(?!-)([\w./-]+\.sh)\b")
_COMPOSE = re.compile(r"\bdocker(?:\s+compose|-compose)\b")
_PKG_NAME = re.compile(r"@?[\w.-]+(?:/[\w.-]+)?")
_MAX_BYTES = 200_000


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _needs_docker(script: Path) -> bool:
    try:
        if script.is_symlink() or not script.is_file() or script.stat().st_size > _MAX_BYTES:
            return False
        lines = script.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return False
    return any(_COMPOSE.search(ln) for ln in lines if not ln.lstrip().startswith("#"))


def direct_app(svc: dict, repo_dir: Path, wd: str = "") -> dict | None:
    """Kok betik docker compose isteyen bir bash dosyasiysa uye uygulamayi dogrudan calistiran servis; yoksa None."""
    from backend.services import detector_node
    root = (repo_dir / wd) if wd else repo_dir
    run = re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+", "", (svc.get("run_command") or "").strip())
    m = _SCRIPT.match(run)
    if m is None or re.search(r"&&|\|\||;|\|", run):
        return None
    name, rest = m.group(1), m.group(2)
    body = _json(root / "package.json").get("scripts", {})
    b = _BASH.match(body.get(name, "")) if isinstance(body, dict) and isinstance(body.get(name), str) else None
    if b is None:
        return None
    script = (root / b.group(1)).resolve()
    if not script.is_relative_to(root.resolve()) or not _needs_docker(script):
        return None
    pkg = detector_node.workspace_app_package(root, ignore_root_scripts=True)
    data = _json(pkg) if pkg else {}
    pkg_name = data.get("name")
    scripts = data.get("scripts")
    if not isinstance(pkg_name, str) or not _PKG_NAME.fullmatch(pkg_name) or not isinstance(scripts, dict) or name not in scripts:
        return None
    return {**svc, "run_command": f"pnpm --filter {pkg_name} run {name}{rest}"}
