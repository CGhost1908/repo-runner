"""Fix #918: calisma akisinin asama gecislerine `[PHASE] <ad> start|end t=+<sn>` isareti (yalniz olcum).

Kanit: >900 sn suren supheli basarilar (revel-backend 1968 sn, manyfold 1048,9 sn, geoserver-cloud 2671 sn) indirme, derleme
ve saglik beklemesine bolunemedi; trial gunlugunde asama zaman damgasi yoktu (leftovers.md:1668, Madde 10dp).

Isaretler `run["logs"]` listesine YAZILMAZ: urun `logs[-40:]`, `logs[log_start:]` gibi kuyruk/dilim okur ve bir satir fazla
kuyrugu kaydirirdi. Ayri `run["phase_marks"]` listesine `[gunluk_uzunlugu, satir]` cifti olarak duser; deneme dongusu
gunlugu dosyaya yazarken `merge` ile satirlari yerlerine koyar. Zaman monotonik saatle, kosunun ilk isaretinden olculur.
"""
import re
import time
from typing import Callable, Optional

PHASE_RE = re.compile(r"^\[PHASE\] (\S+) (start|end) t=\+(\d+(?:\.\d+)?)\s*$")


def is_phase_line(line) -> bool:
    return isinstance(line, str) and line.startswith("[PHASE] ")


class PhaseClock:
    """Bir `_execute_pipeline` cagrisinin isaretleyicisi. Yeniden deneme ayni run_id ile ic ice cagrilir: `t0` kosu sozlugunde
    tutulur (t monoton kalir), acik asamalar cagriya ozeldir (`close_all` yalniz kendi actiklarini kapatir)."""

    def __init__(self, run: dict, run_id: str = "", clock: Callable[[], float] = time.monotonic, echo: bool = True) -> None:
        self._run, self._id, self._clock, self._echo = run, run_id, clock, echo
        self._run.setdefault("phase_t0", clock())
        self._run.setdefault("phase_marks", [])
        self._open: list[str] = []

    def _emit(self, name: str, kind: str) -> None:
        t = max(0.0, self._clock() - self._run["phase_t0"])
        line = f"[PHASE] {name} {kind} t=+{t:.1f}"
        self._run["phase_marks"].append([len(self._run.get("logs", [])), line])
        if self._echo:
            try:
                print(f"[{self._id}] {line}", flush=True)
            except Exception:
                pass

    def start(self, name: str) -> None:
        self._open.append(name)
        self._emit(name, "start")

    def end(self, name: str) -> None:
        if name in self._open:
            self._open.remove(name)
            self._emit(name, "end")

    def close_all(self) -> None:
        for name in reversed(list(self._open)):
            self.end(name)


def merge(logs: list[str], marks: Optional[list]) -> list[str]:
    """Gunluk satirlarina isaretleri kaydedildikleri yere koyar (yalniz dosyaya yazmak icin; siniflandirma ham gunluge bakar)."""
    if not marks:
        return list(logs)
    out: list[str] = []
    pending = sorted(((int(p), str(l)) for p, l in marks), key=lambda x: x[0])
    i = 0
    for pos, line in enumerate(logs):
        while i < len(pending) and pending[i][0] <= pos:
            out.append(pending[i][1])
            i += 1
        out.append(logs[pos])
    out.extend(line for _, line in pending[i:])
    return out
