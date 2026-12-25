"""Fix #782: uygulamanin acilista cagirdigi harici komut kapsayicida yoksa Debian paketi bir kez kurulup yeniden denenir.

Satirlar manyfold3d/manyfold 658a627.log 1863-1866'dan. Docker/ag yok.
"""
import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest
from backend.services import missing_command as mc

LOG = ["bin/rails aborted!", "Errno::ENOENT: No such file or directory - f3d (Errno::ENOENT)",
       "/app/app/lib/file_handlers/f3d_cli.rb:5:in 'Kernel#`'", "/app/app/lib/file_handlers/f3d_cli.rb:5:in 'FileHandlers::F3dCli.readers'",
       "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
CMD = ('docker run --rm --name rr_manyfold_8308 -p 8308:8308 -v C:/x:/app -w /app ruby:3.4.13 sh -c "(apt-get update && apt-get '
       "install -y --no-install-recommends libassimp-dev || echo 'UYARI'); bundle install && bundle exec rails server\"")


@pytest.mark.parametrize("lines,name", [
    (LOG, "f3d"),
    (["Error: spawn ffmpeg ENOENT"], "ffmpeg"),
    (['panic: exec: "pandoc": executable file not found in $PATH'], "pandoc"),
    (['  File "/usr/lib/python3.12/subprocess.py", line 1955, in _execute_child',
      "FileNotFoundError: [Errno 2] No such file or directory: 'ffmpeg'"], "ffmpeg"),
    (["FileNotFoundError: [Errno 2] No such file or directory: 'config'"], None),                      # dosya, komut degil
    (["Errno::ENOENT: No such file or directory @ rb_sysopen - config (Errno::ENOENT)"], None),
    (["Errno::ENOENT: No such file or directory - /opt/bin/f3d (Errno::ENOENT)"], None),
    (["Errno::ENOENT: No such file or directory - x;rm (Errno::ENOENT)"], None),
    (["Error: spawn docker ENOENT"], None), (["Error: spawn npm ENOENT"], None),                       # yetki / dil araci
])
def test_signature(lines, name):
    assert mc.missing(lines) == name


def _plan(run=None, cmd=CMD, proven=True, asked=None):
    def prove(image, name):
        (asked if asked is not None else []).append((image, name))
        return proven
    return mc.plan_retry(run if run is not None else {}, LOG, {"run_command": cmd}, prove)


def test_package_is_proven_with_apt_in_the_same_image_first():
    run, asked = {}, []
    svc, name = _plan(run, asked=asked)
    assert asked == [("ruby:3.4.13", "f3d")] and name == "f3d"
    assert "sh -c \"(apt-get update && apt-get install -y --no-install-recommends f3d ||" in svc["run_command"]
    assert "libassimp-dev" in svc["run_command"]                                   # onceki deneme korunur
    assert _plan(run) is None                                                       # ayni komut ikinci kez denenmez


def test_unproven_package_or_other_images_change_nothing():
    run = {}
    assert _plan(run, proven=False) is None and _plan(run, proven=True) is None    # sorgu da bir kez
    assert _plan(cmd=CMD.replace("ruby:3.4.13", "ruby:3.4-alpine")) is None
    assert _plan(cmd="bundle exec rails server") is None


def test_proof_checks_the_package_really_ships_the_command(monkeypatch):
    calls = []
    monkeypatch.setattr(mc.subprocess, "run", lambda argv, **kw: calls.append(argv) or SimpleNamespace(returncode=0))
    assert mc.apt_ships("ruby:3.4.13", "f3d")
    assert calls[0][:3] == ["docker", "run", "--rm"] and "-v" not in calls[0]
    assert "apt-get download f3d" in calls[0][-1] and "dpkg -c" in calls[0][-1] and "(bin|sbin|games)/f3d" in calls[0][-1]
    monkeypatch.setattr(mc.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("docker", 1)))
    assert not mc.apt_ships("ruby:3.4.13", "f3d")


@pytest.mark.parametrize("name,text", [
    ("docker/base.dockerfile", "FROM ruby:3.4\nRUN apk add --no-cache --repository=http://x/testing f3d=4.0.1-r0\n"),
    (".devcontainer/setup.sh", "sudo apt-get install -y \\\n    libassimp-dev \\\n    f3d \\\n    imagemagick\n"),
    ("Dockerfile", "RUN apt-get update && apt-get install -y f3d\n"),
])
def test_repo_evidence_is_named(tmp_path, name, text):
    assert mc.repo_evidence(tmp_path, "f3d") is None
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert mc.repo_evidence(tmp_path, "f3d") == name and mc.repo_evidence(tmp_path, "f3") is None


def test_wired_into_the_exit_chain(tmp_path, monkeypatch):
    seen, logs = [], []

    async def pipeline(run_id, req):
        seen.append(req.services[0].run_command)

    monkeypatch.setitem(routes.active_runs, "r782", {"logs": list(LOG), "status": "running"})
    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(mc, "apt_ships", lambda image, name: True)
    stack = SimpleNamespace(run_command=CMD, install_command=None, entrypoint=None, framework="rails", is_standard=True)
    assert asyncio.run(routes._retry_after_exit("r782", RunRequest(port=8308), tmp_path, tmp_path, stack, logs.append))
    assert len(seen) == 1 and "recommends f3d ||" in seen[0] and any("#782" in ln for ln in logs)
