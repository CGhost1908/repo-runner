"""Fix #804: uygulama konteynerine bellek siniri verilir; sinirsiz tek derleme butun Docker motorunu donduruyordu.

intelligentwolf/WolfStack (1190620) son paketi derlerken motorun 4,8 GB bellegini ve takasini doldurdu; `docker ps` ve
`docker rm` bile yanit vermedi, ayni anda kosan uygulama da dustu (2026-12-25'te iki kez). Sinirla cekirdek yalniz tasan
konteyneri sonlandirir (exit 137) ve neden `oom_classify` ile soylenir. Motora kucuk bir pay birakilir, takas taninir.
"""
import subprocess
from functools import lru_cache
from typing import Optional

_MB = 1024 * 1024
RESERVED_MB = 768  # motor, veritabani yan konteynerleri ve ag surecleri
MIN_LIMIT_MB = 1024  # daha kucuk motorda sinir yarardan cok zarar verir
# Fix #810: genis takas motoru yine dondurdu (WolfStack 00:43, sinir 4147 MB + 2488 MB takas): sayfalama diski bogar, cekirdek
# konteyneri sonlandirmaya sira getiremez. Kisa takas ani artisi karsilar, surekli tasan derleme exit 137 ile biter.
SWAP_MB = 512
_LIMIT_FLAGS = ("--memory", "-m", "--memory-swap")


@lru_cache(maxsize=1)
def _engine_memory() -> int:
    done = subprocess.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, text=True, timeout=10,
                          stdin=subprocess.DEVNULL)
    return int(done.stdout.strip())  # hata onbellege alinmaz


def engine_memory() -> Optional[int]:
    """Docker motorunun toplam bellegi (bayt); ogrenilemezse None."""
    try:
        return _engine_memory()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def limited(cmd: list[str], total: Optional[int]) -> list[str]:
    """`docker run` komutuna bellek siniri ekler; baska komut, kendi siniri olan komut ya da bilinmeyen bellek aynen kalir."""
    if cmd[:2] != ["docker", "run"] or not total or any(t.split("=", 1)[0] in _LIMIT_FLAGS for t in cmd):
        return list(cmd)
    limit = total // _MB - RESERVED_MB
    if limit < MIN_LIMIT_MB:
        return list(cmd)
    return [*cmd[:2], "--memory", f"{limit}m", "--memory-swap", f"{limit + SWAP_MB}m", *cmd[2:]]
