"""Fix #653: biten kurulumun ciktisi, arkada kalan bir alt surec boruyu acik tuttugu icin sonsuza kadar beklenmez.

Kanit (Crossmint/crossmint-sdk e7d2f80): son satir `Done in 10m 7.2s`; surec bittigi icin `[WAIT]` nabzi da kesildi, ama
`for line in process.stdout` borunun kapanmasini bekledi ve sure doldu; uygulama hic baslatilmadi. Boru, kurulum betiklerinin
actigi ve ciktiyi devralan yan surecler (derleyici sunucusu, arka plan servisi) olunceye kadar kapanmaz.
Surec bittikten sonra GRACE_S boyunca yeni satir gelmezse okuma birakilir; satir geldikce beklenir, cikti kaybolmaz.
Arkada kalan surec oldurulmez.
"""
import threading
import time
from typing import Callable

GRACE_S = 10.0
_POLL_S = 0.2


def follow(process, on_line: Callable[[str], None], grace: float = GRACE_S) -> bool:
    """Satirlari `on_line`a verir; surec bitip boru kapaninca True, boru acik kaldigi icin birakilinca False."""
    state = {"last": time.monotonic(), "stopped": False}
    failure: list[BaseException] = []

    def read() -> None:
        try:
            for line in process.stdout:
                if state["stopped"]:
                    return
                state["last"] = time.monotonic()
                on_line(line)
        except (OSError, ValueError):
            return  # boru okurken kapandi
        except BaseException as exc:  # geri cagirmanin hatasi cagirana tasinir (eski davranis)
            failure.append(exc)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    exited = None
    while reader.is_alive():
        reader.join(_POLL_S)
        if process.poll() is None:
            continue
        exited = exited or time.monotonic()
        if time.monotonic() - max(exited, state["last"]) >= grace:
            state["stopped"] = True
            break
    if failure:
        raise failure[0]
    return not state["stopped"]
