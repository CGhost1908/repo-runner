import os
import subprocess
import sys

from backend import desktop


def test_alive_detects_running_and_finished_process():
    assert desktop._alive(os.getpid())
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not desktop._alive(p.pid)
