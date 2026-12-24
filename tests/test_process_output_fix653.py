"""Fix #653: kurulum bittikten sonra arkada kalan surec kosuyu bekletmez (Crossmint/crossmint-sdk e7d2f80). Gercek surecler."""
import sys
import time

import pytest

from backend.services import process_output
from backend.services.env_manager import EnvManager

ORPHAN = ("import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)']); "
          "print('Done in 10m 7.2s', flush=True); sys.exit({code})")


def _run(code, tmp_path):
    mgr, out = EnvManager.__new__(EnvManager), []
    mgr._active_procs = {}
    start = time.monotonic()
    rc = mgr._run_pip_cmd([sys.executable, "-c", code], tmp_path, out.append)
    return rc, out, time.monotonic() - start


@pytest.mark.parametrize("code", [0, 3])
def test_finished_install_does_not_wait_for_a_left_over_process(tmp_path, monkeypatch, code):
    monkeypatch.setattr(process_output.follow, "__defaults__", (1.0,))
    rc, out, took = _run(ORPHAN.format(code=code), tmp_path)
    assert rc == code and out[0] == "Done in 10m 7.2s" and "[INFO]" in out[1] and took < 15


def test_ordinary_output_is_complete_and_adds_no_line(tmp_path):
    rc, out, _ = _run("print('\\n'.join(str(i) for i in range(3000)))", tmp_path)
    assert rc == 0 and out == [str(i) for i in range(3000)]


def test_a_quiet_running_process_is_not_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(process_output.follow, "__defaults__", (0.3,))
    rc, out, _ = _run("import time; print('a', flush=True); time.sleep(2); print('b')", tmp_path)
    assert rc == 0 and out == ["a", "b"]


def test_callback_errors_reach_the_caller(tmp_path):
    mgr = EnvManager.__new__(EnvManager)
    mgr._active_procs = {}
    with pytest.raises(RuntimeError):
        mgr._run_pip_cmd([sys.executable, "-c", "print('x')"], tmp_path, lambda line: (_ for _ in ()).throw(RuntimeError("dur")))
