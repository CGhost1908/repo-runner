"""Fix #663: surec agacinin baska portu yalniz uygulamanin kendisiyse benimsenir.

Kanit: activist 9ba21b4.log:757-759 (`Ready in 1m 08s -> http://127.0.0.1:5173/`, hemen ardindan :9777 benimsendi), nuxt-hub/core
(:9777, `Local` satiri 8308), una-ui 551180a (:60208, `Local` satiri 8301), exa-studio/ApiVault c022281 (:24678, Vite HMR ucu).
Eski kural istenen port ilk beklemede yanit vermeyince 500 disinda HTTP yaniti veren HER portu uygulama sayiyordu.
Kural, sirayla:
  1. Gunluk benimsenecek portu uygulama adresi olarak duyuruyorsa (`Local: http://localhost:3000/`) benimsenir.
  2. Gunluk ISTENEN portu duyuruyorsa REQUESTED_GRACE_S boyunca o port beklenir (ilk istek dakikalar surebilir).
  3. Duyurulmayan port ancak HTML sayfa sunuyorsa ve gunluk QUIET_S'dir susmussa (derleme bitti) benimsenir.
Hata ayiklayici / HMR / devtools satirlari ve Repo Runner'in kendi satirlari duyuru sayilmaz.
"""
import asyncio
import re
import time
from typing import Awaitable, Callable, Iterable, Optional

import httpx

REQUESTED_GRACE_S = 90.0
RECHECK_S = 30.0  # ilk aramada istenen port zaten duyurulmussa ona taninan ek sure
QUIET_S = 20.0
_ESCAPES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]")
_OWN_PREFIX = re.compile(r"^\[[A-Z_]+ :(\d+)\] ?")
_LAUNCH = re.compile(r"\s*--> Step 4(?: \[[^\]]*:(\d+)\])?: Launching")
_RUNNER_LINE = re.compile(r"^(?:\s*-->|\$ |> |\[(?:SIDECAR|PORT|RETRY|SUCCESS|WAIT|ENV|migrate)\])|Awaiting port response:|Fix #\d+")
_NOT_THE_APP = re.compile(r"debugger|inspector|devtools|\bHMR\b|\bwss?://|hot[- ]reload|refused|ECONN|EADDR|\bproxy\b|"
                          r"\b(?:error|failed|cannot|unable)\b|already in use", re.IGNORECASE)
_HOST = r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|(?:192\.168|10\.\d{1,3})\.\d{1,3}\.\d{1,3})"


def clean_lines(lines: Iterable, port: Optional[int] = None) -> list[str]:
    """Son baslatmadan sonraki uygulama satirlari; `port` verilirse cok servisli kosuda yalniz o servisinkiler."""
    rows = [_ESCAPES.sub("", str(x)) for x in list(lines or ())]
    start = 0
    for i, row in enumerate(rows):
        if (m := _LAUNCH.match(row)) and (port is None or m.group(1) in (None, str(port))):
            start = i + 1
    rows = rows[start:]
    tagged = [(_OWN_PREFIX.match(x), x) for x in rows]
    own = [x[m.end():] for m, x in tagged if m and int(m.group(1)) == port]
    return [x for x in (own or [x for m, x in tagged if not m]) if x.strip() and not _RUNNER_LINE.search(x)]


def announces(lines: Iterable[str], port: int) -> bool:
    """Bir satir uygulamanin bu portta actigi yerel adresi yaziyor mu (`clean_lines` ciktisi beklenir)."""
    address = re.compile(rf"{_HOST}:{port}(?!\d)|\b(?:listening|running|serving|started)\b[^\n]{{0,60}}?(?:\bport\b\D{{0,4}}|\s:){port}(?!\d)",
                         re.IGNORECASE)
    return any(address.search(x[:2000]) and not _NOT_THE_APP.search(x[:2000]) for x in lines)


async def serves_page(port: int) -> bool:
    """Kok adres HTML sayfa (ya da sayfaya yonlendirme / giris istegi) donuyor mu; HMR ucu 426, API ucu JSON doner."""
    async with httpx.AsyncClient() as client:
        for host in ("127.0.0.1", "localhost"):
            try:
                res = await client.get(f"http://{host}:{port}/", timeout=4.0)
            except httpx.HTTPError:
                continue
            if 300 <= res.status_code < 400:
                return True
            return ((res.status_code < 300 or res.status_code in (401, 403))
                    and "text/html" in res.headers.get("content-type", "").lower())
    return False


class Adoption:
    """Bir servisin yan port kararlari. `page` None ise (sayfa denetimi verilmedi) 3. kuralin HTML kosulu aranmaz."""

    def __init__(self, port: int, read_logs: Callable[[], Iterable], page: Optional[Callable[[int], Awaitable[bool]]] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._port, self._read, self._page, self._clock = port, read_logs, page, clock
        self._count, self._changed = 0, clock()
        self._requested_since: Optional[float] = None

    def observe(self) -> list[str]:
        rows = clean_lines(self._read(), self._port)
        now = self._clock()
        if len(rows) != self._count:
            self._count, self._changed = len(rows), now
        if self._requested_since is None and announces(rows, self._port):
            self._requested_since = now
        return rows

    def requested_announced(self) -> bool:
        self.observe()
        return self._requested_since is not None

    def ordered(self, found: Iterable[int]) -> list[int]:
        """Istenen port disindaki adaylar; duyurulanlar once."""
        rows = self.observe()
        return sorted((p for p in found if p != self._port), key=lambda p: not announces(rows, p))

    async def allows(self, alt: int) -> bool:
        rows, now = self.observe(), self._clock()
        waiting = self._requested_since is not None and now - self._requested_since < REQUESTED_GRACE_S
        if waiting:
            return False
        if announces(rows, alt):
            return True
        if rows and now - self._changed < QUIET_S:
            return False
        return self._page is None or await self._page(alt)

    async def settle(self, alt: int, clock_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> bool:
        """Ilk aramada tek karar: duyurulmayan sayfa icin gunlugun susmasi en cok QUIET_S beklenir."""
        if await self.allows(alt):
            return True
        if self._requested_since is not None or (self._page is not None and not await self._page(alt)):
            return False
        await clock_sleep(QUIET_S)
        return await self.allows(alt)
