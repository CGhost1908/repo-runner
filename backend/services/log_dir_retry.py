"""Fix #254: Python `logging` yapilandirmasi repo icindeki bir `logs/<x>.log` dosyasini ister, dizin yok -> tek yeniden deneme.

Imza (kanishka-linux/reminiscence): `FileNotFoundError: [Errno 2] No such file or directory: '<yol>/logs/<x>.log'`
ve ardindan `ValueError: Unable to configure handler 'file'`. Dizin surume girmez (bos dizin ya da .gitignore); uygulama
yapilandirmasi dosyayi acmadan once dizini olusturmaz.

Guvenlik (kural yalniz bu dar durumda yazar):
  * yol, hata satirindaki dosya yolu; mutlaka `.log` ile bitmeli, `..` icermemeli;
  * (goreli ise repo kokune gore) COZULMUS yol repo kokunun ICINDE olmali; repo disi yolda hicbir sey yapilmaz;
  * yalniz `<dosya>`'nin ust dizini, tek seviye (`mkdir(parents=False)`) olusturulur; onun da ustu repo icinde var olan, sembolik
    baglanti olmayan bir dizin olmali; dosya olusturulmaz, icerik yazilmaz;
  * ust sinir 1 yeniden deneme (`run[RETRY_KEY]`); ayni komut calisir, hicbir uyari gizlenmez.

Fix #571 (vicorio27/cozmo-companion): `RuntimeError: Directory '<yol>/photos' does not exist` (starlette StaticFiles).
Calisma aninda dolan klasor surume girmemis; yukaridaki guvenlik kosullariyla olusturulur, her klasor bir kez, en cok
MAX_STATIC_DIRS. Derleme ciktisi klasorleri (dist, build...) olusturulmaz: bos arayuz sahte basari olur.
"""
import re
from pathlib import Path, PureWindowsPath
from typing import Optional

RETRY_KEY = "log_dir_retry"
STATIC_KEY = "static_dir_retry"
MAX_STATIC_DIRS = 3
_STATIC = re.compile(r"^RuntimeError: Directory (['\"])(.+)\1 does not exist$")
_BUILD_OUTPUT = {"dist", "build", "out", "output", "public", ".next", ".output", "node_modules", "www"}
_FNF = re.compile(r"FileNotFoundError:.*?No such file or directory:\s*(['\"])(.+?)\1")
_CONFIGURE = re.compile(r"Unable to configure handler")


def _norm(raw: str) -> str:
    """Python repr'i cift ters bolu ('C:\\\\a\\\\b') ya da duz yol verebilir."""
    return raw.replace("\\\\", "\\")


def log_path_from_log(lines) -> Optional[str]:
    """Son `FileNotFoundError ... .log` yolu; ondan SONRA `Unable to configure handler` gelmediyse None."""
    text = [str(l) for l in lines]
    for i in range(len(text) - 1, -1, -1):
        m = _FNF.search(text[i])
        if m and _norm(m.group(2)).lower().endswith(".log"):
            return _norm(m.group(2)) if any(_CONFIGURE.search(t) for t in text[i:i + 80]) else None
    return None


def target_dir_for(raw: str, repo_dir: Path) -> Optional[Path]:
    """Olusturulacak dizin; repo disi, `..` iceren, ust dizini olmayan/sembolik baglanti ya da zaten var olan yolda None."""
    if not raw or "\x00" in raw:
        return None
    parts = re.split(r"[\\/]+", raw)
    if ".." in parts:
        return None
    win = PureWindowsPath(raw)
    candidate = Path(raw) if (win.is_absolute() or raw.startswith("/")) else repo_dir / raw
    try:
        root = repo_dir.resolve()
        log_dir = candidate.parent
        parent = log_dir.parent
        if log_dir.exists() or not parent.is_dir() or parent.is_symlink():
            return None
        parent.resolve().relative_to(root)  # repo disi -> ValueError
        if log_dir.resolve().relative_to(root) == Path("."):
            return None
    except (ValueError, OSError):
        return None
    return log_dir


def static_dir_for(lines, svc: dict, repo_dir: Path) -> Optional[Path]:
    """Fix #571: gunluk sonundaki StaticFiles hatasinin istedigi, olusturulabilir depo ici klasor."""
    m = next((m for x in reversed(list(lines or [])[-15:]) if (m := _STATIC.match(str(x).strip()))), None)
    if m is None:
        return None
    raw = _norm(m.group(2))
    if ".." in re.split(r"[\\/]+", raw) or PureWindowsPath(raw).name.lower() in _BUILD_OUTPUT:
        return None
    absolute = PureWindowsPath(raw).is_absolute() or raw.startswith("/")
    folder = Path(raw) if absolute else repo_dir / (svc.get("working_dir") or ".") / raw
    return target_dir_for(str(folder / "_"), repo_dir)


def _plan_static(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[tuple[dict, Path]]:
    made = run.get(STATIC_KEY, [])
    target = static_dir_for(lines, svc, repo_dir) if len(made) < MAX_STATIC_DIRS else None
    if target is None:
        return None
    try:
        target.mkdir(parents=False, exist_ok=False)
    except OSError:
        return None
    run[STATIC_KEY] = [*made, str(target)]
    return {**svc, "install_command": None}, target


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[tuple[dict, Path]]:
    """Tek yeniden deneme karari -> (ayni servis, olusturulan dizin). Donerse dizin olusturulmus ve `run[RETRY_KEY]` yazilmistir."""
    if not svc.get("run_command"):
        return None
    if static := _plan_static(run, lines, svc, repo_dir):
        return static
    if run.get(RETRY_KEY):
        return None
    raw = log_path_from_log(lines)
    if not raw:
        return None
    target = target_dir_for(raw, repo_dir)
    if target is None:
        return None
    try:
        target.mkdir(parents=False, exist_ok=False)
    except OSError:
        return None
    run[RETRY_KEY] = str(target)
    return {**svc, "install_command": None}, target


def retryable_while_alive(run: dict, lines, repo_dir: Path) -> bool:
    """Fix #278: #254 imzasi var ama surec hala yasiyor ve plan_retry olusturacak dizin hazir mi (hicbir sey olusturmaz)."""
    if run.get(RETRY_KEY):
        return False
    raw = log_path_from_log(lines)
    return bool(raw) and target_dir_for(raw, repo_dir) is not None
