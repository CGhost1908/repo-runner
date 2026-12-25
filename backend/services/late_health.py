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
from backend.services.early_verdict import workers_keep_dying

LATE_HEALTH_S = 300.0  # ilk kontrolden sonra ek izleme suresi
CHECK_WINDOW_S = 10.0
EXIT0_PORT_GRACE_S = 60.0  # 0 ile cikan baslatici (start /b, -d) icin portun acilmasini bekleme suresi
CRASH_WAITING = re.compile(
    r"app crashed - waiting for file changes|Application startup failed\. Exiting\."
    r"|Waiting for file changes before restarting|Failed running '[^']+'"
    r"|exited \(code=[1-9]\d*[^)]*\); waiting for file changes", re.IGNORECASE)  # mx-space/core
_LOG_WINDOW = 30
POLL_S = 1.0
DISCOVER_EVERY_S = 10.0  # istenen port yanit vermedikce surec agacinin baska portunu arama araligi
_TASKS: set = set()  # create_task referanslari (cop toplayici gorevi erken silmesin)


def start(coro) -> None:
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def crash_line(logs: list) -> Optional[str]:
    """Son gunluk satirlarinda 'izleyici ayakta ama uygulama coktu' kalibi varsa o satir."""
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
) -> str:
    """Sonuc: 'healthy' | 'crashed' | 'exited' | 'exited0' | 'timeout' | 'stopped'.

    `discover` (istege bagli): surec agacinin dinledigi portlari doner. Verilirse istenen port yanit vermedikce
    DISCOVER_EVERY_S araliginda cagrilir; baska bir port saglikli yanit verirse benimsenir (uygulama istenen portu
    yok sayip kendi varsayilanini acti, ama gec: ilk arama o anda portu goremedi). Verilmezse davranis ayni.
    `on_port` (Fix #556): benimsenen port cagirana bildirilir; yoksa kosu eski portla kaydedilir (qwen-tts-webui: 7860).
    Fix #665: yerel calistirma komutu da once derleyebilir (crossmint-sdk: on paketlik `pnpm run build && ...` zinciri). Derleme
    ilerledikce sure, kapsayicidaki olcut ve ust sinirla (build_progress) STEP_S'lik dilimlerle uzar; satir sureden
    STEP_S once yazilir ki deneme dongusu da kendi sinirini zamaninda uzatsin.
    Baska portun uygulama sayilma kosullari port_adoption modulunde (Fix #663)."""
    clock = clock or asyncio.get_running_loop().time
    started = clock()
    deadline = started + budget_s
    next_discover = clock() + DISCOVER_EVERY_S
    exit0_deadline: Optional[float] = None
    adoption = port_adoption.Adoption(port, lambda: run.get("logs") or [], serves_page, clock)  # Fix #663
    progress = build_progress.BuildProgress(lambda: port_adoption.clean_lines(run.get("logs"), port), port, clock)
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
        if (code is None and deadline - clock() <= build_progress.STEP_S and progress.active()
                and deadline - started + build_progress.STEP_S <= build_progress.BUILD_CAP_S):
            deadline += build_progress.STEP_S
            log(f"{build_progress.EXTEND_MARKER}: {int(clock() - started)} sn geçti, bekleme uzatılıyor (en çok "
                f"{int(build_progress.BUILD_CAP_S)} sn). / Still building; waiting longer.")
        # 0 ile cikan baslaticida surec yok: run_id verilirse check_health hemen False doner
        if await check_health(port, timeout_seconds=window_s, run_id=None if code == 0 else run_id):
            on_healthy()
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
    log(f"[ERROR] {waited} sn ek beklemeye rağmen :{port} portu yanıt vermedi. / No response on :{port} "
        f"after {waited} more seconds.")
    run["health_timeout"] = True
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
