"""Dongu: biten denemenin imaji hemen silinir, suren denemeninkine dokunulmaz."""
import subprocess

import pytest

from tools.trials import loop

_ROWS = ["rr_agentum:latest 2026-12-24 18:50:00", "rr_daiv:latest 2026-12-24 18:51:00", "node:22 2026-12-24 18:40:00",
         "postgres:16-alpine 2026-12-24 18:40:00", "user/tool:1 2026-01-01 10:00:00", "python:3.12 2026-12-24 18:40:00"]


@pytest.mark.parametrize("roomy, expected", [(True, ["rr_agentum:latest"]), (False, ["rr_agentum:latest", "node:22"])])
def test_own_image_goes_and_bases_only_when_tight(roomy, expected):
    assert loop.finished_trial_images(_ROWS, {"python:3.12"}, "agentum", roomy) == expected

REAL_CACHE_DIRS = loop.CACHE_DIRS  # conftest test sirasinda bosaltir


def test_running_containers_image_is_kept(monkeypatch):
    calls = []

    def run(cmd, **_):
        calls.append(cmd[1:])
        out = {"images": "a b", "ps": "rr_daiv\nnode:22\n"}.get(cmd[1], "")
        if cmd[1:3] == ["image", "inspect"]:
            out = "\n".join(_ROWS)
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(loop.subprocess, "run", run)
    monkeypatch.setattr(loop, "free_disk_gb", lambda: 5.0)
    loop.release_docker_space("agentum")
    assert next(c for c in calls if c[0] == "rmi")[1:] == ["rr_agentum:latest", "python:3.12"]
    assert ["builder", "prune", "-f", "--filter", "until=15m"] in calls


def test_docker_down_is_harmless(monkeypatch):
    def run(cmd, **_):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(loop.subprocess, "run", run)
    loop.release_docker_space("agentum")


def test_download_caches_are_cleared_only_when_idle(monkeypatch, tmp_path):
    folders = [tmp_path / "pip", tmp_path / "pnpm-cache"]
    monkeypatch.setattr(loop, "CACHE_DIRS", tuple(folders))
    monkeypatch.setattr(loop, "CACHE_PRUNE_CMDS", ())
    for busy in (True, False):
        for folder in folders:
            folder.mkdir(exist_ok=True)
        loop.prune_caches(busy=busy)
        assert [f.exists() for f in folders] == [busy, busy]


def test_pip_and_pnpm_metadata_are_in_the_list():
    names = {"/".join(d.parts[-2:]) for d in REAL_CACHE_DIRS}
    assert {"pip/cache", "Local/pnpm-cache", "pnpm/store"} <= names


def test_tests_cannot_reach_the_real_caches():
    assert loop.CACHE_DIRS == () and REAL_CACHE_DIRS
