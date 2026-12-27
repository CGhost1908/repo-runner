"""Docker Desktop sunucunun alt sureci olarak baslatilmaz: sunucu agaci kapatilinca Docker da kapaniyordu."""
import os
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import env_manager as em


@pytest.mark.skipif(os.name != "nt", reason="Docker Desktop baslatma yalniz Windows'ta")
def test_docker_desktop_is_started_through_a_short_lived_launcher(monkeypatch, tmp_path):
    exe = tmp_path / "Docker" / "Docker" / "Docker Desktop.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    codes = iter([1, 0])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=next(codes)))
    monkeypatch.setattr(em.time, "sleep", lambda _s: None)
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **k: started.append(cmd))

    assert em.EnvManager.ensure_docker_daemon() is True
    assert started == [["cmd.exe", "/d", "/c", "start", "", str(exe)]]
