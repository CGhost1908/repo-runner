"""Discover kurulabilirlik kontrolu: bir repo Repo Runner ile tek tikla calisir mi?

Repo calisma alanina sig klonlanir (Runner sonra ayni klonu kullanir), StackDetector ile algilanir ve
sonuc reponun son push zamaniyla birlikte onbellege yazilir; push degismedikce yeniden klonlanmaz.
"""
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from backend.services.scope import OUT_OF_SCOPE_REASONS

_logger = logging.getLogger(__name__)

CHECK_STORE = "discover-checks.json"
DEFAULT_MAX_MB = 200
_NAME_PART = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_UNKNOWN = {"", "unknown", "generic_http"}
_LOCK = threading.Lock()


def _max_kb() -> int:
    try:
        return max(1, int(os.environ.get("REPO_RUNNER_CHECK_MAX_MB", DEFAULT_MAX_MB))) * 1024
    except ValueError:
        return DEFAULT_MAX_MB * 1024


def _repo_url(full_name: str) -> str:
    parts = (full_name or "").split("/")
    if len(parts) != 2 or any(not _NAME_PART.match(p) or p in {".", ".."} for p in parts):
        raise ValueError(f"Geçersiz repo adı: {full_name!r}")
    return f"https://github.com/{parts[0]}/{parts[1]}"


def classify(stack_info: Any) -> dict:
    """Algilama sonucunu Discover rozetine cevirir: runnable, out_of_scope ya da unknown."""
    fw = getattr(stack_info, "framework", None) or ""
    if fw in OUT_OF_SCOPE_REASONS:
        return {"verdict": "out_of_scope", "framework": fw, "reason": OUT_OF_SCOPE_REASONS[fw]}
    services = getattr(stack_info, "services", None) or []
    has_command = bool(getattr(stack_info, "run_command", None)) or any(
        isinstance(s, dict) and s.get("run_command") for s in services)
    if fw in _UNKNOWN or not has_command:
        return {"verdict": "unknown", "framework": fw or None,
                "reason": "Çalıştırma komutu bulunamadı; Runner'da elle yapılandırma gerekebilir."}
    return {"verdict": "runnable", "framework": fw, "reason": None}


def _store(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / CHECK_STORE


def _read(workspace_dir: Path) -> dict:
    try:
        data = json.loads(_store(workspace_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        _logger.warning("Kurulabilirlik önbelleği okunamadı: %s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _write(workspace_dir: Path, url: str, result: dict) -> None:
    with _LOCK:
        data = {**_read(workspace_dir), url: result}
        path = _store(workspace_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def cached_check(workspace_dir: Path, url: str, pushed_at: Optional[str]) -> Optional[dict]:
    hit = _read(workspace_dir).get(url)
    if hit and hit.get("pushed_at") == pushed_at:
        return hit
    return None


def _default_prepare(url: str) -> Path:
    from backend.config import get_settings
    from backend.models import RunRequest
    from backend.services.repo_manager import RepoManager
    return RepoManager(get_settings()).prepare_repo(RunRequest(repo_url=url))


def _default_analyze(path: Path) -> Any:
    from backend.services.detector import StackDetector
    return StackDetector().analyze(path, port=8000)


def _default_find_recipe(url: str, workspace_dir: Path):
    from backend.services.project_meta import ProjectMetaManager
    return ProjectMetaManager.find_cached_recipe(url, workspace_dir)


def check_repo(
    workspace_dir: Path, full_name: str, pushed_at: Optional[str], size_kb: int, *,
    prepare: Callable[[str], Path] = _default_prepare,
    analyze: Callable[[Path], Any] = _default_analyze,
    find_recipe: Callable[[str, Path], Any] = _default_find_recipe,
) -> dict:
    url = _repo_url(full_name)
    hit = cached_check(workspace_dir, url, pushed_at)
    if hit:
        return hit
    base = {"url": url, "pushed_at": pushed_at, "checked_at": time.time()}

    recipe_hit = find_recipe(url, Path(workspace_dir))
    if recipe_hit:
        result = {**base, "verdict": "verified", "framework": recipe_hit[1].get("framework"),
                  "reason": "Repo Runner'da daha önce başarıyla çalıştırıldı."}
        _write(workspace_dir, url, result)
        return result

    if int(size_kb or 0) > _max_kb():
        result = {**base, "verdict": "too_large", "framework": None,
                  "reason": f"Repo {int(size_kb) // 1024} MB; kontrol sınırı {_max_kb() // 1024} MB."}
        _write(workspace_dir, url, result)
        return result

    try:
        target = prepare(url)
        result = {**base, **classify(analyze(target))}
    except Exception as exc:  # klon/algilama hatasi kullaniciya gosterilir, onbellege yazilmaz
        _logger.warning("Kurulabilirlik kontrolü başarısız (%s): %s", url, exc)
        return {**base, "verdict": "error", "framework": None, "reason": str(exc)[:300]}
    _write(workspace_dir, url, result)
    return result
