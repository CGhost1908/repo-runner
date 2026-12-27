"""Kapsayici icinde derleme/kurulum surerken saglik bekleme suresini uzatir.

Kapsayicida derleme calistirma adiminin icindedir; sabit 900 sn derlemeyi de sayiyordu. 24 Aralik 2026 taramasinda
850 sn'den uzun surup basarisiz olan 17 deneme icinde 10'u kesildigi anda hala derleniyordu (qarax, WolfStack, miru,
pretalx ...); referee_hub derlemeyi bitirip veritabanini kurarken kesildi. Sure yalniz ILERLEME kaniti varken uzar.
"""
import asyncio
import re
import time
from typing import Awaitable, Callable, Optional

BUILD_IDLE_S = 300.0   # son derleme izinden sonra uygulamaya taninan sure
BUILD_CAP_S = 2700.0   # saglik beklemesinin kesin ust siniri
STEP_S = 60.0          # her uzatmada beklenen dilim
SAMPLE_S = 3.0
EXTEND_MARKER = "[WAIT] Derleme sürüyor"  # deneme dongusu da kendi sinirini bu satirla uzatir

_PREFIX = re.compile(r"^\s*\[[A-Z_]+ :(\d+)\]\s*")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Repo Runner'in kendi satirlari ilerleme sayilmaz. Fix #422: Maven de `[INFO] ...` yazar; onun satirlari ayirt edilir
_OWN_LINE = re.compile(r"^(?:\[(?!INFO\] (?:---|Building |Compiling |BUILD |Reactor ))[A-Z]+\]|-->|\$ )")
_MAVEN_SILENT = r"\[INFO\] (?:Compiling \d+ source files?\b.*|--- \S+:(?!(?:run|java|dev|start)\b)[\w-]+ .*)"
# Uzun sure cikti vermeden calisan adimlar: son satir buysa derleme hala suruyor demektir
# (cargo buyuk bir paketi ya da baglamayi dakikalarca sessiz surdurur; bitince `Finished` yazar)
_SILENT_BUILD = re.compile(r"^\s*(?:Compiling \S+ v.*|> Task :(?!\S*(?:bootRun|:run)\b)\S+.*|Building\.\.\.|Building wheels? for .*|Preparing metadata .*|Determining projects to restore\.\.\.|"
                           + _MAVEN_SILENT + r")\s*$")
# Fix #659: `tsc --watch` / `nest start --watch` ilk derlemeyi bitirene kadar susar, uygulama ancak ondan sonra baslar
# (usetrmnl/kuroshiro e7d2f80.log:351,353: 3 dk 44 sn). concurrently'nin `[BACKEND]` oneki _OWN_LINE'a da benzer.
_WATCH_START = re.compile(r"^.{0,60}\bStarting compilation in watch mode\.\.\.\s*$")
_WATCH_DONE = re.compile(r"^.{0,60}\bFound \d+ errors?\. Watching for file changes\.\s*$")
_BUILD_LINE = re.compile(
    r"^\s*(?:Compiling |Downloading |Downloaded |Checking |Fresh |Building |Installing |Collecting |Restored |Unpacking |"
    r"Setting up |Get:\d+ |> Task :|\[\d+/\d+\]|\[INFO\] (?:Building|Compiling|--- \S+:(?!(?:run|java|dev|start)\b)[\w-]+ )|go: downloading |"
    r"Progress: resolved|Done in [\d.]+|added \d+ packages|Resolved, downloaded and extracted|Status: Downloaded newer image|.*\.(?:csproj|cs)\b.*(?:warning|->)|.*-> .*\.dll|"
    # Fix #404: imaj katmanlari ve JS derleyicileri (tsdown `ℹ`/`✔ Build complete in`, vite, next build). Gelistirme sunucusunun `Compiled`
    # satiri bilerek yok: izleme dongusu beklemeyi sinira kadar uzatirdi
    r"[0-9a-f]{12}: (?:Pulling|Download|Verifying|Extracting|Pull complete)|ℹ .*(?:Build start|entry: |\d (?:[kM]?B)\b)|"
    # Fix #670: dx (Dioxus) `862.16s  INFO Compiled [114/396]: utf_types`; rust-ui/ui 980 sn'de derlenirken kesildi
    r"[\d.]+s\s+INFO Compiled \[\s*\d+/\d+\]|"
    # Fix #792: composer paketleri ve sayaci, PHP eklentisi derlemesi (real-estate 658a627: 482 paket, 5 eklenti)
    r"- (?:Installing|Downloading|Syncing) \S+/\S+ \(|\d+/\d+ \[[=>-]+\]\s+\d+%|Generating (?:optimized )?autoload files|"
    r"/bin/(?:ba)?sh \S*/libtool --|"
    # Fix #665: tsup (`ESM Build start`, `CJS ⚡️ Build success in 1380ms`), monorepo paketleri sirayla derlenirken
    r"(?:\S+\s+){0,2}(?:ESM|CJS|IIFE|DTS) (?:\S+ )?Build (?:start|success)\b|"
    r"✔ Build complete in|✓ \d+ modules transformed|✓ built in|Creating an optimized production build)")


def _service_lines(logs: list, port: int) -> list[str]:
    """Bu portun servis satirlari (cok servisli kosuda `[BACKEND :8308] ...`); onekli satir yoksa hepsi."""
    rows = [(_PREFIX.match(x), x) for x in (_ANSI.sub("", str(l)) for l in logs)]
    mine = [x[m.end():] for m, x in rows if m and int(m.group(1)) == port]
    return [x for x in (mine or [x for m, x in rows if not m])
            if x.strip() and (not _OWN_LINE.match(x) or _WATCH_START.match(x) or _WATCH_DONE.match(x))]


# Fix #671: dx sayaci dolmadan derleme bitmez; tek parca BUILD_IDLE_S'den uzun surebilir (rust-ui/ui c8cf84f: 394/396'da kesildi)
_COUNTER = re.compile(r"^\s*[\d.]+s\s+INFO Compiled \[\s*(\d+)/(\d+)\]")


# Fix #665: tsup tip dosyalarini ayri iscide sessizce uretir; araya ESM/CJS satirlari girdigi icin son satira bakmak yetmez
_DTS_START = re.compile(r"^\s*(?:\S+\s+){0,2}DTS Build start\s*$")
_DTS_END = re.compile(r"\bDTS (?:\S+ )?Build (?:success|error)\b|error occurred in dts build", re.IGNORECASE)


# Fix #692: basladigini ve bittigini yazan JS derlemeleri; arasi dakikalarca sessiz (open-fixture-library 4866749: webpackbar).
# Next'in istek gelince derleyen `○ Compiling /` satiri bilerek yok: o sirada port zaten aciktir.
_JOBS = tuple((re.compile(start, re.I), re.compile(end, re.I)) for start, end in (
    (r"\[webpackbar\]\s+ℹ Compiling (?P<name>\w+)", r"\[webpackbar\]\s+\S+ (?P<name>\w+): Compiled\b"),
    (r"\bvite v[\d.]+\S* building\b.*\bfor production", r"(?:✓ )?\bbuilt in [\d.]+|error during build|Build failed in"),
    (r"Creating an optimized production build", r"Compiled (?:successfully|with\b)|Failed to compile"),
    (r"Linting and checking validity of types|Collecting page data|Generating static pages",
     r"Route \((?:app|pages)\)|Failed to compile|Build error occurred"),
    (r"[ℹ●] Building (?P<name>client|server)\b", r"✔ (?:Vite |Nuxt Nitro )?(?P<name>client|server) built in"),
    (r"Building Nuxt for production", r"\bBuild complete\b")))
_JOBS_FAILED = re.compile(r"\bnpm (?:ERR!|error)\s|\bELIFECYCLE\b")


def _job_key(kind: int, line: str, match: re.Match) -> tuple[int, str, str]:
    """Ayni anda kosan paketler satir onekiyle ayrilir (`packages/ui build: `); sayi, isaret ve `[nitro]` gibi etiket sayilmaz."""
    prefix = re.sub(r"\[\w+\]|[^A-Za-z@/ -]", "", line[:match.start()]).strip()
    return kind, prefix, (match.groupdict().get("name") or "").lower()


def _open_jobs(jobs: frozenset, line: str) -> frozenset:
    if _JOBS_FAILED.search(line):
        return frozenset()
    for kind, (start, end) in enumerate(_JOBS):
        if m := start.search(line):
            return jobs | {_job_key(kind, line, m)}
        if m := end.search(line):
            jobs = jobs - {_job_key(kind, line, m)}
    return jobs


def _silent_step(line: str) -> bool:
    if m := _COUNTER.match(line):
        return int(m.group(1)) < int(m.group(2))
    return bool(_SILENT_BUILD.match(line) or _WATCH_START.match(line))


def _build_trace(line: str) -> bool:
    return bool(_BUILD_LINE.match(line)) or _silent_step(line)


class BuildProgress:
    """Gunlugu izler ve son derleme izinin zamanini tutar."""

    def __init__(self, read_logs: Callable[[], list], port: int, clock: Callable[[], float] = time.monotonic,
                 idle_s: float = BUILD_IDLE_S) -> None:
        self._read, self._port, self._clock, self._idle = read_logs, port, clock, idle_s
        self._seen = 0
        self._silent = False
        self._open_dts = 0
        self._jobs: frozenset = frozenset()
        self._last_build: Optional[float] = None

    def observe(self) -> None:
        lines = _service_lines(self._read(), self._port)
        fresh, self._seen = lines[self._seen:], len(lines)
        if not fresh:
            return
        before = self._jobs
        for line in fresh:
            self._jobs = _open_jobs(self._jobs, line)
        if self._silent or before != self._jobs or any(_build_trace(x) for x in fresh):
            self._last_build = self._clock()  # sessiz adim simdi bitti ya da yeni derleme satiri geldi
        self._silent = _silent_step(fresh[-1])
        for line in fresh:
            if _DTS_START.match(line):
                self._open_dts += 1
            elif _DTS_END.search(line):
                self._open_dts = max(0, self._open_dts - 1)

    def note_build(self) -> None:
        """Fix #682: gunluk disi kanit (surec listesi): kurulum su anda suruyor."""
        self._last_build = self._clock()

    def active(self) -> bool:
        self.observe()
        return self._silent or self._open_dts > 0 or bool(self._jobs) or (self._last_build is not None and self._clock() - self._last_build <= self._idle)


async def wait_healthy(check: Callable[[float], Awaitable[bool]], progress: BuildProgress, base_s: float,
                       alive: Callable[[], bool], log: Callable[[str], None],
                       clock: Callable[[], float] = time.monotonic, cap_s: float = BUILD_CAP_S,
                       settled: Optional[Callable[[], bool]] = None,
                       installing: Optional[Callable[[], Awaitable[bool]]] = None) -> bool:
    """`check(sure)` ile base_s bekler; derleme ilerledikce STEP_S'lik dilimlerle, en cok cap_s'ye kadar surdurur.

    `alive()` False ise (surec bitti, kullanici durdurdu, sunucu 500 donuyor) uzatilmaz.
    `settled()` True ise (Fix #574/#575: port hicbir zaman acilmayacak) bekleme hemen False ile biter.
    `installing()` (Fix #682) yalniz gunlukte iz kalmayinca sorulur; True ise bu an derleme izi sayilir (BUILD_IDLE_S gecerli)."""
    async def building() -> bool:
        if progress.active():
            return True
        if installing is None or not await installing():
            return False
        progress.note_build()
        return True

    async def sample() -> None:
        while not (settled and settled()):
            progress.observe()
            await asyncio.sleep(SAMPLE_S)

    async def wait(seconds: float) -> bool:
        probe = asyncio.create_task(check(seconds))
        try:
            await asyncio.wait({probe, sampler}, return_when=asyncio.FIRST_COMPLETED)
            return probe.done() and probe.result()
        finally:
            probe.cancel()

    start = clock()
    sampler = asyncio.create_task(sample())
    try:
        ok = await wait(base_s)
        while not ok and not sampler.done() and alive() and clock() - start + STEP_S <= cap_s and await building():
            log(f"{EXTEND_MARKER}: {int(clock() - start)} sn geçti, bekleme uzatılıyor (en çok {int(cap_s)} sn). / "
                "Still building; waiting longer.")
            ok = await wait(STEP_S)
        return ok
    finally:
        sampler.cancel()
