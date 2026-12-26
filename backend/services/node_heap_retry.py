"""Fix #857: Node kendi yigin sinirinda duserse (makine degil V8 siniri) ayni komut daha genis sinirla bir kez denenir.

Kanit (besidka/besidka d9e830c): `Mark-Compact 4078.6 (4099.0)`, `FATAL ERROR: Reached heap limit`, cikis 134. V8 varsayilan
siniri ~4 GB'tir; `nuxt dev` sunucu paketini kurarken doldu. Sinir 1,5 katina cikar, toplam bellegin yarisini gecmez. Surec
yiginin disinda da bellek kullanir: ayni repo 6 GB sinirla 14,5 GB'a cikti, takas dosyasi diski 1,7 GB'a indirdi (e048d28).
Bu yuzden bos bellek yeni sinirin HEADROOM katindan azsa denenmez, bellek ipucu (Fix #53) gosterilir. Depo kendi sinirini
veriyorsa (`--max-old-space-size`) ya da komut konteynerdeyse kural calismaz.
"""
import ctypes
import os
import re
from typing import Optional

from backend.services.named_env_retry import ENV_KEY

RETRY_KEY = "node_heap_retry"
GROWTH = 1.5
HEADROOM = 2.5
MB = 1024 * 1024
_LIMIT = re.compile(r"FATAL ERROR: .*(?:Reached heap limit|JavaScript heap out of memory)")
_HEAP = re.compile(r"Mark-Compact\b.*?\(([\d.]+)\)\s*->")
_OWN_LIMIT = "max-old-space-size"


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in ("total", "free", "page_total", "page_free", "virtual", "virtual_free", "extended")]


def memory_mb() -> Optional[tuple[int, int]]:
    """(toplam, bos) fiziksel bellek, MB; okunamazsa None."""
    try:
        if os.name == "nt":
            status = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return status.total // MB, status.free // MB
        page = os.sysconf("SC_PAGE_SIZE")
        return os.sysconf("SC_PHYS_PAGES") * page // MB, os.sysconf("SC_AVPHYS_PAGES") * page // MB
    except (AttributeError, OSError, ValueError):
        return None


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    """Ayni komutlu servis ya da None; donerse `run[RETRY_KEY]` ve NODE_OPTIONS (`run["retry_env"]`) yazilir."""
    command = str(svc.get("run_command") or "")
    text = [str(line) for line in lines or ()]
    given = run.get(ENV_KEY) or {}
    options = given.get("NODE_OPTIONS") or os.environ.get("NODE_OPTIONS") or ""
    if run.get(RETRY_KEY) or not command or command.startswith("docker ") or _OWN_LIMIT in command + options:
        return None
    heaps = [float(m[1]) for m in map(_HEAP.search, text) if m]
    memory = memory_mb() if heaps and any(map(_LIMIT.search, text)) else None
    if memory is None:
        return None
    total, free = memory
    limit = int(min(heaps[-1] * GROWTH, total / 2))
    if limit <= heaps[-1] * 1.1 or free < limit * HEADROOM:
        return None
    run[RETRY_KEY] = True
    run[ENV_KEY] = {**given, "NODE_OPTIONS": f"{options} --max-old-space-size={limit}".strip()}
    return {**svc, "install_command": None}
