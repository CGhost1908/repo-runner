"""Fix #138: ilk saglik kontrolunden sonra portu arka planda izlemeye devam eder.

Docker'siz calistirmalarda ilk kontrol 40 sn surer; ardindan "Awaiting port response" yazilir ve is_healthy bir daha
guncellenmezdi. 40 sn'den yavas acilan uygulama hicbir zaman basarili, coken surec (una-ui: 'echo No start script'
0 ile cikti; saccofrancesco/supremebot: uvicorn 'Application startup failed. Exiting.'; nodemon 'app crashed') hicbir
zaman basarisiz gorunmuyordu; kullanici ve deneme dongusu sonsuza kadar bekliyordu.
"""
import asyncio
import re
from typing import Awaitable, Callable, Optional

from backend.services import build_progress, port_adoption
from backend.services.early_verdict import crashed_reloader, workers_keep_dying

LATE_HEALTH_S = 300.0  # ilk kontrolden sonra ek izleme suresi
CHECK_WINDOW_S = 10.0
# Fix #838 (OregonDigital/OD2 2667a2c): sunucu sure dolmadan 160 sn once acildi, istegi kabul edip ilk sayfayi hazirliyordu (Rails
# gelistirme kipi varliklari ilk istekte derler). Baglanti kabul edilmis tek istek en cok bu kadar beklenir; sure ondan once bitmez.
FIRST_PAGE_S = 600.0
EXIT0_PORT_GRACE_S = 60.0  # 0 ile cikan baslatici (start /b, -d) icin portun acilmasini bekleme suresi
CRASH_WAITING = re.compile(
    r"app crashed - waiting for file changes|Application startup failed\. Exiting\."
    r"|Waiting for file changes before restarting|Failed running '[^']+'"
    r"|exited \(code=[1-9]\d*[^)]*\); waiting for file changes", re.IGNORECASE)  # mx-space/core
_LOG_WINDOW = 30
POLL_S = 1.0
DISCOVER_EVERY_S = 10.0  # istenen port yanit vermedikce surec agacinin baska portunu arama araligi
_TASKS: set = set()  # create_task referanslari (cop toplayici gorevi erken silmesin)


# Fix #784: urunun sozunu verdigi bekleme; deneme dongusu ayni satirdan okur (OpenWeightlifting 286 sn erken kesildi)
LATE_WAIT_LINE = re.compile(r"\[INFO\] \[[A-Z_]+\] .*en çok (\d+) sn daha bekleniyor \(Fix #606\)")


# Fix #836: tek servisli kosuda ayni soz bu satirla verilir, suresi LATE_HEALTH_S'tir. Dongu bilmiyordu: OregonDigital/OD2 ce89317
# kapsayicida 20 dk kurulumdan sonra acildi, 300 sn'lik ek izlemenin ancak ilk dakikasinda kesildi.
SPAWNED_MARKER = "[INFO] Process spawned (PID active). Awaiting port response"


def promised_wait(line) -> Optional[int]:
    """Gunluk satirinin sozunu verdigi ek bekleme (sn); soz yoksa None."""
    if not isinstance(line, str):
        return None
    if m := LATE_WAIT_LINE.match(line):
        return int(m.group(1))
    return int(LATE_HEALTH_S) if line.startswith(SPAWNED_MARKER) else None


def late_wait_line(role: str, port: int, budget_s: float) -> str:
    return (f"[INFO] [{role.upper()}] Süreç çalışıyor, :{port} portu henüz açılmadı; en çok {int(budget_s)} sn daha "
            "bekleniyor (Fix #606). / Still starting; waiting for the port.")


def start(coro) -> None:
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def crash_line(logs: list) -> Optional[str]:
    """Son gunluk satirlarinda 'izleyici ayakta ama uygulama coktu' kalibi varsa o satir."""
    if crashed := crashed_reloader(logs):  # Fix #766
        return crashed
    for line in reversed([str(x) for x in logs[-_LOG_WINDOW:]]):
        if CRASH_WAITING.search(line):
            return line.strip()
    return None


_EXCEPTION_LINE = re.compile(r"^(?:[A-Za-z_][\w.]*\.)?[A-Z]\w*(?:Error|Exception)\b(?:: |$)|^Exception: ")
EXCEPTION_TAIL = 25


def ended_with_exception(lines) -> bool:
    """Fix #592 (ikp4success/shopasource): sunucu yoneticisi (hypercorn) isci sureci istisnayla olunce 0 koduyla kapaniyor;
    gunluk sonunda istisna satiri varsa bu bir dususdur. Yardim metni basip biten komut (istisna yok) dusus sayilmaz."""
    return any(_EXCEPTION_LINE.match(str(x)) for x in list(lines or [])[-EXCEPTION_TAIL:])


def answer_hooks(runner, run_id: str) -> dict:
    """`watch` icin Fix #683 argumanlari; calistirici desteklemiyorsa bos (davranis ayni)."""
    if not hasattr(runner, "wait_answer"):
        return {}
    hooks = {"answer": lambda port: runner.wait_answer(port, run_id), "last_status": lambda: runner.last_status(run_id)}
    if hasattr(runner, "preparing_page"):
        hooks["preparing"] = lambda: runner.preparing_page(run_id, FIRST_PAGE_S)
    return hooks


async def watch(
    run: dict,
    run_id: str,
    proc,
    port: int,
    check_health: Callable[..., Awaitable[bool]],
    log: Callable[[str], None],
    on_healthy: Callable[[], None],
    on_failed: Callable[[str], None],
    budget_s: float = LATE_HEALTH_S,
    window_s: float = CHECK_WINDOW_S,
    clock: Callable[[], float] = None,
    discover: Optional[Callable[[], Awaitable[list]]] = None,
    on_port: Optional[Callable[[int], None]] = None,
    serves_page: Optional[Callable[[int], Awaitable[bool]]] = None,
    answer: Optional[Callable[[int], Awaitable[bool]]] = None,
    last_status: Optional[Callable[[], Optional[int]]] = None,
    on_server_error: Optional[Callable[[], Awaitable[bool]]] = None,
    preparing: Optional[Callable[[], bool]] = None,
    spent_s: float = 0.0,
) -> str:
    """Sonuc: 'healthy' | 'crashed' | 'exited' | 'exited0' | 'timeout' | 'stopped'.

    `discover` (istege bagli): surec agacinin dinledigi portlari doner. Verilirse istenen port yanit vermedikce
    DISCOVER_EVERY_S araliginda cagrilir; baska bir port saglikli yanit verirse benimsenir (uygulama istenen portu
    yok sayip kendi varsayilanini acti, ama gec: ilk arama o anda portu goremedi). Verilmezse davranis ayni.
    `on_port` (Fix #556): benimsenen port cagirana bildirilir; yoksa kosu eski portla kaydedilir (qwen-tts-webui: 7860).
    Fix #665: yerel calistirma komutu da once derleyebilir (crossmint-sdk: on paketlik `pnpm run build && ...` zinciri). Derleme
    ilerledikce sure, kapsayicidaki olcut ve ust sinirla (build_progress) STEP_S'lik dilimlerle uzar; satir sureden
    STEP_S once yazilir ki deneme dongusu da kendi sinirini zamaninda uzatsin.
    Baska portun uygulama sayilma kosullari port_adoption modulunde (Fix #663).
    Fix #683: `check_health` her pencerede basamaklara bastan baslar ve pencere sonunda istegi keser; her istegi window_s'den
    uzun suren sayfa hic kabul edilmiyordu. `answer` ayni anda TEK istegi kesmeden bekler; olcut aynidir.
    Fix #800: `on_server_error` (istege bagli) port HTTP 5xx dondugunde bir kez cagrilir; True donerse onarim (yan servis
    veritabaninda `migrate`) calismistir ve kosu saglikli isaretlendiyse 'healthy' doner. Verilmezse davranis ayni."""
    patient = asyncio.create_task(answer(port)) if answer is not None else None
    try:
        return await _watch(run, run_id, proc, port, check_health, log, on_healthy, on_failed, budget_s, window_s, clock,
                            discover, on_port, serves_page, patient, last_status, on_server_error, preparing, spent_s)
    finally:
        if patient is not None:
            patient.cancel()


async def _watch(run, run_id, proc, port, check_health, log, on_healthy, on_failed, budget_s, window_s, clock, discover,
                 on_port, serves_page, patient: Optional[asyncio.Task], last_status,
                 on_server_error=None, preparing: Optional[Callable[[], bool]] = None, spent_s: float = 0.0) -> str:
    clock = clock or asyncio.get_running_loop().time
    started = clock()
    deadline = started + budget_s
    next_discover = clock() + DISCOVER_EVERY_S
    exit0_deadline: Optional[float] = None
    adoption = port_adoption.Adoption(port, lambda: run.get("logs") or [], serves_page, clock)  # Fix #663
    progress = build_progress.BuildProgress(lambda: port_adoption.clean_lines(run.get("logs"), port), port, clock)
    repair_tried = False
    while clock() < deadline:
        status = run.get("status")
        if str(getattr(status, "value", status) or "").lower() in ("stopped", "failed"):
            return "stopped"
        code = proc.poll()
        if code is not None and code != 0:
            on_failed(f"[ERROR] Application process exited unexpectedly (Exit code: {code}).")
            return "exited"
        if code == 0:
            exit0_deadline = exit0_deadline if exit0_deadline is not None else clock() + EXIT0_PORT_GRACE_S
            if clock() >= exit0_deadline:
                on_failed("[ERROR] Başlatma komutu 0 koduyla bitti ve port açılmadı: sunucu başlatılmadı. / The start "
                          "command exited with code 0 and no port opened: no server was started.")
                return "exited0"
        line = crash_line(run.get("logs") or [])
        if line:
            on_failed(f"[ERROR] Uygulama çöktü; izleyici süreç dosya değişikliği bekliyor: {line[:200]} / The app "
                      "crashed and its watcher is waiting for file changes.")
            return "crashed"
        if workers_keep_dying(run.get("logs")):  # Fix #575
            on_failed("[ERROR] Sunucu ayakta ama işçi süreçleri açılışta sürekli hata ile kapanıyor; yukarıdaki hataya bakın. / "
                      "The server's worker processes keep exiting at start-up.")
            return "crashed"
        progress.observe()
        if (code is None and deadline - clock() <= build_progress.STEP_S
                and ((preparing is not None and preparing())  # Fix #838; kendi siniri FIRST_PAGE_S
                     # Fix #840: derleme siniri surecin basindan sayilir (`spent_s`); izleme siniri ikiye katlamaz
                     or (progress.active()
                         and spent_s + deadline - started + build_progress.STEP_S <= build_progress.BUILD_CAP_S))):
            deadline += build_progress.STEP_S
            log(f"{build_progress.EXTEND_MARKER}: {int(clock() - started)} sn geçti, bekleme uzatılıyor (en çok "
                f"{int(build_progress.BUILD_CAP_S)} sn). / Still building; waiting longer.")
        # 0 ile cikan baslaticida surec yok: run_id verilirse check_health hemen False doner
        healthy = await check_health(port, timeout_seconds=window_s, run_id=None if code == 0 else run_id)
        answered = patient is not None and patient.done() and not patient.exception() and patient.result()
        if healthy or (answered and proc.poll() is None):
            on_healthy()
            return "healthy"
        if on_server_error is not None and not repair_tried and last_status is not None and (last_status() or 0) >= 500:
            repair_tried = True  # Fix #800: sunucu 40 sn'lik ilk pencereden sonra acildi; 5xx'e onarim yalniz burada denenir
            if await on_server_error() and run.get("is_healthy"):
                return "healthy"
        if discover is not None and code is None and clock() >= next_discover:
            next_discover = clock() + DISCOVER_EVERY_S
            for alt in adoption.ordered(await discover()):
                if await check_health(alt, timeout_seconds=4.0, run_id=run_id) and await adoption.allows(alt):
                    log(f"[PORT] App ignored requested port :{port} and is listening on :{alt}; using it.")
                    if on_port is not None:
                        on_port(alt)
                    on_healthy()
                    return "healthy"
        await asyncio.sleep(POLL_S)
    waited = int(deadline - started)
    status = last_status() if last_status is not None else None
    run["health_timeout"] = True
    if status is not None and status >= 500:  # Fix #683: port acik, yanit var; "yanit vermedi" yaniltiyordu
        log(f"[ERROR] Sunucu :{port} portunda ayakta ama isteklere HTTP {status} dönüyor ({waited} sn boyunca): uygulama hatası "
            f"(ulaşılamayan arka uç, veritabanı vb.). / The server is up on :{port} but answers HTTP {status}: application error.")
        return "timeout"
    log(f"[ERROR] {waited} sn ek beklemeye rağmen :{port} portu yanıt vermedi. / No response on :{port} "
        f"after {waited} more seconds.")
    return "timeout"


class ServiceView(dict):
    """Fix #606: cok servisli kosuda `watch`in okudugu kosu kaydi. Gunluk yalniz bu servisin satirlaridir, durum asil kosununkidir;
    `health_timeout` servise yazilir: deneme dongusu bu isareti asil kosuda gorunce kosuyu bitirirdi."""

    def __init__(self, run: dict, own_lines: Callable[[], list]):
        super().__init__()
        self._run, self._own_lines = run, own_lines

    def get(self, key, default=None):
        if key == "logs":
            return self._own_lines()
        return self._run.get(key, default) if key == "status" else super().get(key, default)
