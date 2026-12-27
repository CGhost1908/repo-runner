"""Fix #640: srtab/daiv (920b55a) `Uvicorn running on https://0.0.0.0:8000`; yayim (8308) pod'da oldugundan #172/#308 https'i denemedi."""
import subprocess
import sys
import time

import pytest

from backend.services import sidecars
from backend.services.process_runner import ProcessRunner

_CMD = ["docker", "run", "--network", "container:rr_pod_daiv", "--rm", "--name", "rr_daiv_8308", "rr_daiv"]


def test_ports_come_from_the_joined_pod(monkeypatch):
    seen = []

    def docker(args):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, "8000/tcp -> 127.0.0.1:8308\n", "")

    monkeypatch.setattr(sidecars, "_docker", docker)
    assert sidecars.joined_pod_ports(_CMD) == {8000: 8308}
    assert seen == [["port", "rr_pod_daiv"]]


@pytest.mark.parametrize("cmd", [["docker", "run", "-p", "8308:8000", "x"], ["docker", "run", "--network", "host", "x"],
                                 ["python", "app.py"], []])
def test_other_commands_do_not_ask_docker(monkeypatch, cmd):
    monkeypatch.setattr(sidecars, "_docker", lambda args: pytest.fail("docker sorulmamali"))
    assert sidecars.joined_pod_ports(cmd) == {}


def _run(tmp_path, line):
    runner, lines = ProcessRunner(), []
    runner.start("r640", [sys.executable, "-c", f"print({line!r}, flush=True)"], tmp_path, log_cb=lines.append)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not any("Uvicorn" in x for x in lines):
        time.sleep(0.05)
    ports = set(runner._https_ports.get("r640", ()))
    runner.stop("r640")
    return ports


def test_https_line_marks_the_host_port(tmp_path, monkeypatch):
    monkeypatch.setattr(sidecars, "joined_pod_ports", lambda cmd: {8000: 8308})
    assert _run(tmp_path, "INFO:     Uvicorn running on https://0.0.0.0:8000 (Press CTRL+C to quit)") == {8000, 8308}


def test_http_line_never_looks_up_the_pod(tmp_path, monkeypatch):
    monkeypatch.setattr(sidecars, "joined_pod_ports", lambda cmd: pytest.fail("http icin sorulmamali"))
    assert _run(tmp_path, "INFO:     Uvicorn running on http://0.0.0.0:8000") == set()
