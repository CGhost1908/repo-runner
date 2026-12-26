"""Fix #881: baslangic betigi hata verip kapanan veritabani bir kez yeniden baslatilir (go-eagle/eagle 957d778)."""
from types import SimpleNamespace

import pytest

from backend.services import sidecars

LOGS = "[Entrypoint]: /usr/local/bin/docker-entrypoint.sh: running /docker-entrypoint-initdb.d/init.sql\nERROR 1396 (HY000) at line 6"
SVC = {"name": "db", "files": [("a", "b")]}


def _fake_docker(monkeypatch, running="false", logs=LOGS):
    calls = []

    def run(args, **_kw):
        calls.append(args[0])
        return SimpleNamespace(returncode=0, stdout={"inspect": running, "logs": logs}.get(args[0], ""), stderr="")
    monkeypatch.setattr(sidecars, "_docker", run)
    return calls


def test_exited_database_is_started_again_and_the_gap_is_reported(monkeypatch):
    calls, lines = _fake_docker(monkeypatch), []
    assert sidecars._restart_after_init_script(SVC, "c", lines.append) is True
    assert calls == ["inspect", "logs", "start"] and "init.sql" in lines[0] and "eksik" in lines[0]


@pytest.mark.parametrize("svc, running, logs", [
    (SVC, "true", LOGS), (SVC, "false", "error: superuser password is not specified"), ({"name": "db"}, "false", LOGS)])
def test_other_states_are_left_alone(monkeypatch, svc, running, logs):
    calls = _fake_docker(monkeypatch, running, logs)
    assert sidecars._restart_after_init_script(svc, "c", None) is False and "start" not in calls
