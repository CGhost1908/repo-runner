"""Fix #923: pnpm indirirken baglanti sessizce donarsa kurulum sonsuza kadar beklemez.

Kanit (Crossmint/crossmint-sdk 658a627, 2026-12-27): `Packages: +2513` sonrasi son satir `Progress: ... added 2511`; surec iki
acik baglantiyla 20 dakikadan uzun sustu, sure doldu. pnpm'in istek zaman asimi govdesi yarida kalan indirmeyi kesmedi.
Yalniz pnpm ve yalniz indirme asamasi: `Packages: +N` gorulmus, son ilerlemede `added` N'den kucuk ve STALL_S boyunca hic satir
yok. Hepsi eklendikten sonraki betik derlemeleri uzun susabilir, onlara dokunulmaz. Inen paketler pnpm deposunda kalir.
"""
import re

STALL_S = 300.0
MESSAGE = "error: pnpm indirmesi {idle} saniyedir ilerlemiyor, kurulum kesildi (ETIMEDOUT)"  # node_network_retry (#743) tanir
_TOTAL = re.compile(r"^Packages: \+(\d+)")
_ADDED = re.compile(r"^Progress: .*\badded (\d+)(, done)?")


class Watch:
    def __init__(self, command: list[str], now: float):
        self._pnpm = any(re.split(r"[\\/]", t)[-1].lower() in ("pnpm", "pnpm.cmd") for t in command[:5])
        self._total = self._added = 0
        self._last = now

    def feed(self, line: str, now: float) -> None:
        self._last = now
        if m := _TOTAL.match(line):
            self._total, self._added = int(m.group(1)), 0
        elif m := _ADDED.match(line):
            self._added = self._total if m.group(2) else int(m.group(1))

    def stalled(self, now: float) -> bool:
        return self._pnpm and self._added < self._total and now - self._last >= STALL_S
