"""Masaustu paketinin backend girisi (PyInstaller ile tek exe, Tauri yan sureci olarak baslatir).

run.py'den farki: reload yok, yalniz 127.0.0.1, port REPO_RUNNER_PORT (varsayilan 7001).
"""
import os
import sys
import threading
import time

import uvicorn

from backend.main import app

PARENT_POLL_S = 2.0


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _watch_parent(pid: int) -> None:
    """Tauri zorla kapanir ya da coker ise kapanis olayi gelmez: backend ve calistirdigi uygulamalar yetim kalmasin."""
    while _alive(pid):
        time.sleep(PARENT_POLL_S)
    from backend.api.routes import process_runner
    for run_id in list(process_runner._processes):
        try:
            process_runner.stop(run_id)
        except Exception:
            pass
    os._exit(0)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure") and sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parent = os.environ.get("REPO_RUNNER_PARENT_PID")
    if parent and parent.isdigit():
        threading.Thread(target=_watch_parent, args=(int(parent),), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("REPO_RUNNER_PORT", "7001")), log_level="info")


if __name__ == "__main__":
    main()
