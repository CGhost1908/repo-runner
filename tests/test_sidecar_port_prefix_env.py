"""Komut onundeki `KEY=VALUE` atamalari da tasinan yan servis portunu alir (activist, 2026-12-24).

Yan servis adlari yerel uygulamaya komut oneki olarak verilir (Fix #292/#352). Port duzeltmesi yalniz extra_env'e
uygulandigi icin `DATABASE_PORT=5432` oneki dogru portu (61478) eziyordu.
"""
import subprocess
import sys

import pytest

from backend.services import process_runner as pr_module
from backend.services import sidecars
from backend.services.process_runner import ProcessRunner

POD = "rr_pod_activist"


@pytest.fixture
def started_env(monkeypatch, tmp_path):
    seen: dict = {}

    class FakePopen:
        pid, stdout, returncode = 4242, iter(()), 0

        def __init__(self, cmd, **kw):
            seen.update(cmd=cmd, env=kw["env"])

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(pr_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(pr_module.subprocess, "run", lambda c, *a, **k: subprocess.CompletedProcess(c, 0, "", ""))

    def start(prefix, moved):
        monkeypatch.setitem(sidecars._POD_PORT_MAPS, POD, moved)
        runner = ProcessRunner()
        runner.release_previous = lambda key: None
        runner.track_containers("run", [POD])
        runner.start("run", [*prefix, sys.executable, "manage.py"], tmp_path)
        return seen["env"]

    return start


def test_prefix_port_follows_the_moved_sidecar(started_env):
    env = started_env(["DATABASE_HOST=127.0.0.1", "DATABASE_PORT=5432", "DATABASE_NAME=activist"], {5432: 61478})
    assert (env["DATABASE_HOST"], env["DATABASE_PORT"], env["DATABASE_NAME"]) == ("127.0.0.1", "61478", "activist")


def test_prefix_url_follows_the_moved_sidecar(started_env):
    env = started_env(["DATABASE_URL=postgres://u:p@127.0.0.1:5432/app"], {5432: 61478})
    assert env["DATABASE_URL"] == "postgres://u:p@127.0.0.1:61478/app"


def test_prefix_is_untouched_when_nothing_moved(started_env):
    assert started_env(["DATABASE_PORT=5432"], {})["DATABASE_PORT"] == "5432"
