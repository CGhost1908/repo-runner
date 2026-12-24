"""Kapsayicinin saglik beklemesini, sonucu gunlukten belli oldugunda erken bitirir (kosu yine ayni yeniden denemelere gider).

Fix #574 (green-ecolution 4c206d0): vite 5173'te dinledigini yazdi, yayimlanan port 8308'di; port duzeltmesi (#308/#532) 900 sn
beklemeden sonra denenebiliyordu ve deneme suresi doluyordu.
Fix #575 (opendatacube/datacube-ows 4c206d0): gunicorn ayakta ama her iscisi acilista ayni hatayla oluyor
(`Worker (pid:209) exited with code 1.`); ana surec olmedigi icin 15 dakika beklendi.
"""
import re
import time
from typing import Callable

from backend.services import container_web_port_retry, rust_build_retry

OTHER_PORT_GRACE_S = 45.0  # baska portu bildiren uygulama istenen portu da bu surede acmadiysa acmayacak
DEAD_WORKERS = 10
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_WORKER_DIED = re.compile(r"\[ERROR\] Worker \(pid:\s*\d+\) exited with code [1-9]\d*|\bChild process \[\d+\] died\b")
_LAUNCH = "--> Step 4"


def last_launch(lines) -> list[str]:
    """Son baslatma satirindan (dahil) sonraki satirlar: onceki denemenin cokmesi bu denemeye sayilmaz."""
    items = [str(x) for x in (lines or ())]
    return items[max((i for i, x in enumerate(items) if x.startswith(_LAUNCH)), default=0):]


def workers_keep_dying(lines) -> bool:
    return sum(bool(_WORKER_DIED.search(_ANSI.sub("", x))) for x in last_launch(lines)) >= DEAD_WORKERS


def listens_on_other_port(run: dict, lines) -> bool:
    """Port duzeltmesi (#308) bu kosuda uygulanabilir mi; hicbir sey yazmaz."""
    items = last_launch(lines)
    cmd = next((x[2:] for x in items if x.startswith("$ docker run ")), "")
    return container_web_port_retry.plan_retry(dict(run), items, {"run_command": cmd}) is not None


def watcher(run: dict, clock: Callable[[], float] = time.monotonic) -> Callable[[], bool]:
    """Beklemenin bosuna oldugu anlasilinca True donen yoklama."""
    since: list[float] = []

    def settled() -> bool:
        lines = list(run.get("logs") or [])
        if workers_keep_dying(lines) or rust_build_retry.doomed(run, lines):  # ikincisi Fix #578
            return True
        if not listens_on_other_port(run, lines):
            since.clear()
            return False
        since.append(clock())
        return since[-1] - since[0] >= OTHER_PORT_GRACE_S

    return settled
