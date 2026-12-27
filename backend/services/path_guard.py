"""Fix #55/#56: repo kokunun disina cikan calisma klasoru / dosya yolu reddi (paylasilan yardimci).

Girdi kaynaklari guvenilmez sayilir: topluluk tarifi, /run govdesi, algilayici ve AI planlayici ciktisi
(README uzerinden prompt injection ile yonlendirilebilir). Mutlak yol, surucu harfi ve '..' reddedilir;
symlink/junction kacisi resolve() + is_relative_to ile yakalanir.
"""
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional

REFUSAL_TEMPLATE = "Güvenlik: çalışma klasörü repo dışında ({})"

_SAFE_DIR_PART = re.compile(r"^[\w.@+-]+$")


def refusal_message(raw) -> str:
    return REFUSAL_TEMPLATE.format(raw)


def resolve_inside(root: Path, rel, *, strict_names: bool = True) -> Optional[Path]:
    """root altindaki goreli yolu cozer; disari cikiyorsa None.
    strict_names=True: her parca [\\w.@+-] olmali (kabuk metakarakteri yok; Fix #55 davranisi)."""
    raw = str(rel or ".").strip() or "."
    parts = [p for p in re.split(r"[\\/]", raw) if p not in ("", ".")]
    if PureWindowsPath(raw).anchor or PurePosixPath(raw).is_absolute() or ".." in parts:
        return None
    if strict_names and any(not _SAFE_DIR_PART.match(p) for p in parts):
        return None
    try:
        root_r = Path(root).resolve()
        cand = root_r.joinpath(*parts).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return cand if cand.is_relative_to(root_r) else None


def is_inside(root: Path, path: Path) -> bool:
    """Kod tarafindan kurulmus (mutlak olabilen) yol, resolve sonrasi root altinda mi?"""
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except (OSError, RuntimeError, ValueError):
        return False
