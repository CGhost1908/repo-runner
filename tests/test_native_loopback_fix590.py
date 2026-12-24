"""Fix #590: yerelde calisan uygulama aga acilmaz; konteyner komutlari ve kullanicinin ayari degismez."""
import socket
import sys
import time

import pytest

from backend.services.native_loopback import ALLOW_ENV, bind_locally
from backend.services.process_runner import ProcessRunner


@pytest.fixture(autouse=True)
def no_lan(monkeypatch):
    monkeypatch.delenv(ALLOW_ENV, raising=False)


@pytest.mark.parametrize("cmd, expected", [
    (["erasedub.exe", "webui", "--host", "0.0.0.0", "--port", "8301"], ["erasedub.exe", "webui", "--host", "127.0.0.1", "--port", "8301"]),
    (["python", "manage.py", "runserver", "0.0.0.0:8308"], ["python", "manage.py", "runserver", "127.0.0.1:8308"]),
    (["php", "-S", "0.0.0.0:8301"], ["php", "-S", "127.0.0.1:8301"]),
    (["python", "-c", "x", '[["npm","run","dev","--host","0.0.0.0"]]'], ["python", "-c", "x", '[["npm","run","dev","--host","127.0.0.1"]]']),
])
def test_native_command_binds_to_this_computer(cmd, expected):
    assert bind_locally(cmd, {}, set())[0] == expected


@pytest.mark.parametrize("cmd", [
    ["docker", "run", "--rm", "node:24", "sh", "-c", "vite --host 0.0.0.0"],
    ["python", "-c", "x", '[["docker","run","node:24","vite --host 0.0.0.0"]]'],
    ["app", "--version", "10.0.0.0"],
])
def test_container_command_and_other_numbers_are_untouched(cmd):
    assert bind_locally(cmd, {}, set())[0] == cmd


def test_only_assigned_environment_changes():
    env = {"GRADIO_SERVER_NAME": "0.0.0.0", "HOST": "0.0.0.0"}
    _, out, changed = bind_locally(["python", "app.py"], env, {"GRADIO_SERVER_NAME"})
    assert (out["GRADIO_SERVER_NAME"], out["HOST"], changed) == ("127.0.0.1", "0.0.0.0", True)
    assert out["STREAMLIT_SERVER_ADDRESS"] == "127.0.0.1" and env["GRADIO_SERVER_NAME"] == "0.0.0.0"


def test_lan_access_can_be_requested(monkeypatch):
    monkeypatch.setenv(ALLOW_ENV, "1")
    cmd = ["app", "--host", "0.0.0.0"]
    assert bind_locally(cmd, {}, set()) == (cmd, {}, False)


def test_started_process_really_listens_only_on_loopback(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    script = tmp_path / "s.py"
    script.write_text("import socket,sys,time\ns=socket.create_server((sys.argv[1],int(sys.argv[2])))\n"
                      "print('ADRES',s.getsockname()[0],flush=True)\ntime.sleep(20)\n", encoding="utf-8")
    lines: list[str] = []
    runner = ProcessRunner()
    runner.start("r590", [sys.executable, str(script), "0.0.0.0", str(port)], tmp_path, log_cb=lines.append)
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not any("ADRES" in x for x in lines):
            time.sleep(0.1)
    finally:
        runner.stop("r590")
    assert any("ADRES 127.0.0.1" in x for x in lines) and any("Fix #590" in x for x in lines)
