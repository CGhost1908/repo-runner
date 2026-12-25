"""Kapsayicinin saglik beklemesini, sonucu gunlukten belli oldugunda erken bitirir (kosu yine ayni yeniden denemelere gider).

Fix #574 (green-ecolution 4c206d0): vite 5173'te dinledigini yazdi, yayimlanan port 8308'di; port duzeltmesi (#308/#532) 900 sn
beklemeden sonra denenebiliyordu ve deneme suresi doluyordu.
Fix #575 (opendatacube/datacube-ows 4c206d0): gunicorn ayakta ama her iscisi acilista ayni hatayla oluyor
(`Worker (pid:209) exited with code 1.`); ana surec olmedigi icin 15 dakika beklendi.
Fix #766 (exa-studio/ApiVault, letsrevel/revel-backend, Abolfazlrwm/docubot, shipkeepdev/shipkeep): gelistirme sunucusunun
yeniden yukleyicisi cokmus uygulamanin ardindan dosya degisikligi bekler; surec yasadigi icin port acilmadan 300 sn daha bekleniyordu.
Fix #795 (mx-space/core c49e348): ayni durum deponun kendi kosucusunda, `[dev] server exited (code=1, ...); waiting for file changes`.
"""
import re
import time
from typing import Callable, Optional

from backend.services import container_web_port_retry, rust_build_retry

OTHER_PORT_GRACE_S = 45.0  # baska portu bildiren uygulama istenen portu da bu surede acmadiysa acmayacak
DEAD_WORKERS = 10
RELOADER_GRACE_S = 20.0  # bu surede kendiliginden yeniden baslamayan izleyici, dosya degismeden baslamaz
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_WORKER_DIED = re.compile(r"\[ERROR\] Worker \(pid:\s*\d+\) exited with code [1-9]\d*|\bChild process \[\d+\] died\b")
_LAUNCH = "--> Step 4"
# Satir basina bagli: `[api] [nodemon] app crashed` birlikte calisan sureclerden yalniz biridir, portu oteki acabilir
_CRASHED = re.compile(
    r"^(?:\[nodemon\] app crashed - waiting for file changes|Failed running '[^']+'\. Waiting for file changes"
    r"|\s*NX\s+(?:Process exited with code [1-9]\d*|Build failed), waiting for changes to restart"
    r"|(?:\[[\w-]+\] )?(?:server|app|process) exited \(code=[1-9]\d*[^)]*\); waiting for file changes"  # Fix #795
    r"|failed to build, error: )")  # air (runner/engine.go)
_THREAD_DIED = re.compile(r"^Exception in thread django-main-thread:")
_CHILD_DIED = re.compile(r"^Process SpawnProcess-\d+:")
_UVICORN_CHILD = re.compile(r"uvicorn[\\/]_subprocess\.py")  # uygulamanin kendi alt sureci ayni basligi basar
_EXCEPTION = re.compile(r"^[A-Za-z_][\w.]*(?:: .*)?$")
_RESTARTED = re.compile(
    r"Watching for file changes with |changed, reloading\.|Starting development server at |Started server process \["
    r"|Application startup complete|detected changes in |restarting due to changes|^Restarting '|NX\s+File change detected"
    r"|^building\.\.\.|-> starting server\b")


def last_launch(lines) -> list[str]:
    """Son baslatma satirindan (dahil) sonraki satirlar: onceki denemenin cokmesi bu denemeye sayilmaz."""
    items = [str(x) for x in (lines or ())]
    return items[max((i for i, x in enumerate(items) if x.startswith(_LAUNCH)), default=0):]


def workers_keep_dying(lines) -> bool:
    return sum(bool(_WORKER_DIED.search(_ANSI.sub("", x))) for x in last_launch(lines)) >= DEAD_WORKERS


def _traceback_ended(rows: list[str]) -> bool:
    """Basliktan sonraki yigin izi istisna satiriyla bitti mi (yarim gunlukte kural imzasi eksik kalir)."""
    said = [x for x in rows if x.strip()]
    return any(x.startswith("Traceback (") for x in said) and any(
        _EXCEPTION.match(x) for x in said[1:] if not x.startswith("Traceback ("))


def crashed_reloader(lines) -> Optional[str]:
    """Fix #766: son baslatmada uygulama coktu ve izleyici dosya degisikligi bekliyorsa cokme satiri, yoksa None."""
    rows = [_ANSI.sub("", x) for x in last_launch(lines)]
    for i in range(len(rows) - 1, -1, -1):
        if _RESTARTED.search(rows[i]):
            return None
        rest = rows[i:]
        if (_CRASHED.match(rows[i]) or (_THREAD_DIED.match(rows[i]) and _traceback_ended(rest))
                or (_CHILD_DIED.match(rows[i]) and _traceback_ended(rest) and any(map(_UVICORN_CHILD.search, rest)))):
            return rows[i].strip()
    return None


def _held(since: list[float], now: float, seconds: float) -> bool:
    since.append(now)
    return now - since[0] >= seconds


def service_watcher(run: dict, port: int, clock: Callable[[], float] = time.monotonic) -> Callable[[], bool]:
    """Fix #766: cok servisli kosuda yalniz bu servisin son baslatmasindan sonraki kendi satirlarina bakan yoklama."""
    since: list[float] = []
    mark = re.compile(rf"\[[A-Z_]+ :{port}\] ?")

    def settled() -> bool:
        logs = [str(x) for x in run.get("logs") or []]
        first = max((i for i, x in enumerate(logs) if x.startswith(_LAUNCH) and f":{port}]" in x), default=0)
        own = [x[m.end():] for x in logs[first:] if (m := mark.match(x))]
        if crashed_reloader(own):
            return _held(since, clock(), RELOADER_GRACE_S)
        since.clear()
        return False

    return settled


def listens_on_other_port(run: dict, lines) -> bool:
    """Port duzeltmesi (#308) bu kosuda uygulanabilir mi; hicbir sey yazmaz."""
    items = last_launch(lines)
    cmd = next((x[2:] for x in items if x.startswith("$ docker run ")), "")
    return container_web_port_retry.plan_retry(dict(run), items, {"run_command": cmd}) is not None


def watcher(run: dict, clock: Callable[[], float] = time.monotonic) -> Callable[[], bool]:
    """Beklemenin bosuna oldugu anlasilinca True donen yoklama."""
    since: list[float] = []
    crashed: list[float] = []

    def settled() -> bool:
        lines = list(run.get("logs") or [])
        if workers_keep_dying(lines) or rust_build_retry.doomed(run, lines):  # ikincisi Fix #578
            return True
        if not crashed_reloader(lines):
            crashed.clear()
        elif _held(crashed, clock(), RELOADER_GRACE_S):
            return True
        if not listens_on_other_port(run, lines):
            since.clear()
            return False
        return _held(since, clock(), OTHER_PORT_GRACE_S)

    return settled
