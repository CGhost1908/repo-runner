"""Fix #769: tek seferlik uzun adim (sema gocu); ciktisi satir satir gunluge akar, ilerledikce suresi uzar.

Kanit (TruePPM/trueppm b979e59): 195 goclu `migrate --noinput` 300 sn'de kesildi. `subprocess.run(capture_output=True)` ciktiyi
adim bitince veriyordu; zaman asiminda ne kadar ilerledigi ve hangi gocte kaldigi gorunmuyordu.
Django `  Applying app.0001_x...` parcasini satir sonu olmadan yazar; yarim kalan satir da gunluge duser: takilan goc odur.
"""
import codecs
import os
import subprocess
import threading
import time
from collections import deque
from typing import Callable, Optional

from backend.services.build_progress import EXTEND_MARKER, STEP_S

IDLE_S = 60.0     # sure doldugunda son cikti bundan eskiyse adim takilmis sayilir, uzatilmaz
MAX_LINES = 400   # gunluge akan satir; fazlasinin yalniz sonu yazilir
TAIL_LINES = 15
_JOIN_S = 5.0


class _Lines:
    def __init__(self, stream, log: Callable[[str], None]) -> None:
        self._stream, self._log = stream, log
        self._partial, self._count = "", 0
        self._tail: deque = deque(maxlen=TAIL_LINES)
        self.last = float("-inf")
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _emit(self, line: str) -> None:
        if not line.strip():
            return
        self._count += 1
        if self._count <= MAX_LINES:
            self._log(f"[migrate] {line}")
        else:
            self._tail.append(line)

    def _pump(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while chunk := self._stream.read1(65536):
            self.last = time.monotonic()
            *lines, self._partial = (self._partial + decoder.decode(chunk)).split("\n")
            for line in lines:
                self._emit(line.rstrip("\r"))

    def finish(self) -> None:
        """Kalan ciktiyi yazar; boruyu acik tutan torun surec varsa en cok _JOIN_S beklenir."""
        self._thread.join(_JOIN_S)
        self._emit(self._partial.rstrip("\r"))
        skipped = self._count - MAX_LINES - len(self._tail)
        if skipped > 0:
            self._log(f"[migrate] ... ({skipped} satır atlandı)")
        for line in self._tail:
            self._log(f"[migrate] {line}")


def _kill(proc: subprocess.Popen) -> None:
    if os.name == "nt":  # venv'in python.exe'si asil yorumlayiciyi cocuk surec olarak acar
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False, stdin=subprocess.DEVNULL)
    else:
        proc.kill()
    proc.wait(timeout=_JOIN_S)


def run(cmd: list[str], *, cwd: str, env: dict[str, str], timeout: float, log: Callable[[str], None],
        cap: Optional[float] = None) -> int:
    """Cikis kodu. `timeout` dolunca adim son IDLE_S icinde cikti yazdiysa STEP_S'lik dilimlerle, en cok `cap`a kadar surer;
    yoksa surec agaci kapatilir ve `subprocess.TimeoutExpired`. Program yoksa OSError."""
    proc = subprocess.Popen(cmd, cwd=cwd, env={**env, "PYTHONUNBUFFERED": "1"}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = _Lines(proc.stdout, log)
    start = time.monotonic()
    limit, end = timeout, max(timeout, cap or timeout)
    try:
        while True:
            try:
                return proc.wait(timeout=max(0.0, start + limit - time.monotonic()))
            except subprocess.TimeoutExpired:
                if limit >= end or time.monotonic() - lines.last > IDLE_S:
                    raise subprocess.TimeoutExpired(cmd, limit) from None
            log(f"{EXTEND_MARKER}: adım {int(limit)} sn'dir ilerliyor, bekleme uzatılıyor (en çok {int(end)} sn). / "
                "The step is still progressing; waiting longer.")
            limit = min(end, limit + STEP_S)
    finally:
        if proc.poll() is None:
            _kill(proc)
        lines.finish()
