"""Fix #591: abrahamalen/alen-abraham.github.io `site/build.py` read_text() ile UTF-8 dosyayi cp1252 okuyup dustu."""
import sys
import time

from backend.services.env_manager import EnvManager
from backend.services.process_runner import ProcessRunner

_SCRIPT = ("from pathlib import Path\n"
           "print('OKUNDU', Path('a.md').read_text() == '\\u201cx\\u201d', flush=True)\n")


def _repo(tmp_path):
    (tmp_path / "a.md").write_text("\u201cx\u201d", encoding="utf-8")
    (tmp_path / "s.py").write_text(_SCRIPT, encoding="utf-8")
    return tmp_path


def test_install_step_reads_utf8(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    lines: list[str] = []
    assert EnvManager()._run_pip_cmd([sys.executable, "s.py"], _repo(tmp_path), lines.append) == 0
    assert any("OKUNDU True" in x for x in lines)


def test_started_app_reads_utf8(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    lines: list[str] = []
    runner = ProcessRunner()
    runner.start("r591", [sys.executable, "s.py"], _repo(tmp_path), log_cb=lines.append)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not any("OKUNDU" in x for x in lines):
        time.sleep(0.1)
    runner.stop("r591")
    assert any("OKUNDU True" in x for x in lines)


def test_user_setting_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONUTF8", "0")
    (tmp_path / "s.py").write_text("import sys; print('KIP', sys.flags.utf8_mode)", encoding="utf-8")
    lines: list[str] = []
    EnvManager()._run_pip_cmd([sys.executable, "s.py"], tmp_path, lines.append)
    assert any("KIP 0" in x for x in lines)
