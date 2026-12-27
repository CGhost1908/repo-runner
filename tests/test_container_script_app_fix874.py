"""Fix #874: kok betik `bash <dosya>.sh` ve dosya `docker compose` istiyorsa kapsayicida uye uygulama dogrudan acilir.

Kanit (next-moe/nextmoe-infra 62aa2dd.log:244-254, :384-394): #228 yeniden denemesi kapsayicida ayni `bash scripts/dev.sh`yi kosturdu,
dev-doctor `docker not on PATH` dedi. Docker soketi baglanmaz; altyapi yan servis olarak verilir. Ag/Docker/surec yok."""
import json

import pytest

from backend.services import container_script_app as csa, node_pm, windows_container as wc

DOCTOR = ["$ bash scripts/dev.sh \"--port\" \"8301\"", "  ✗ running under MINGW64_NT-10.0-26300 (Git Bash / MSYS) — this stack needs WSL2"]
COMPOSE_SH = "#!/usr/bin/env bash\nset -e\n./scripts/dev-doctor.sh\ndocker compose -f docker-compose.dev.yml up -d\nexec pnpm -F './apps/**' run dev\n"


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _repo(tmp_path, root_dev="bash scripts/dev.sh", sh=COMPOSE_SH, app_dev="nuxt dev"):
    _write(tmp_path / "package.json", json.dumps({"name": "root", "private": True, "scripts": {"dev": root_dev}}))
    _write(tmp_path / "pnpm-workspace.yaml", "packages:\n  - apps/*\n")
    _write(tmp_path / "apps/web/package.json", json.dumps(
        {"name": "web", "scripts": {"dev": app_dev}, "devDependencies": {"nuxt": "^3"}}))
    _write(tmp_path / "apps/api/package.json", json.dumps({"name": "@apps/api", "scripts": {"dev": "air"}}))
    if sh is not None:
        _write(tmp_path / "scripts/dev.sh", sh)
    return tmp_path


def _without_apps(repo):
    for sub in ("web", "api"):
        (repo / "apps" / sub / "package.json").unlink()
    return repo


def _svc(**kw):
    return {"framework": "node", "install_command": "pnpm install", "run_command": "pnpm run dev --port 8301",
            "port": 8301, "working_dir": ".", **kw}


def test_member_app_replaces_the_docker_script(tmp_path):
    out = csa.direct_app(_svc(), _repo(tmp_path))
    assert out == _svc(run_command="pnpm --filter web run dev --port 8301")


def test_env_prefix_and_extra_arguments_are_kept(tmp_path):
    out = csa.direct_app(_svc(run_command="PORT=8301 pnpm dev --port 8301 --host 0.0.0.0"), _repo(tmp_path))
    assert out["run_command"] == "pnpm --filter web run dev --port 8301 --host 0.0.0.0"


@pytest.mark.parametrize("make", [
    lambda p: _repo(p, root_dev="nuxt dev"),                                   # betik bash dosyasi degil
    lambda p: _repo(p, sh="#!/bin/bash\nexec pnpm -F './apps/**' run dev\n"),  # dosya docker istemiyor
    lambda p: _repo(p, sh="#!/bin/bash\n# docker compose up -d (eski)\nexec pnpm run dev:apps\n"),  # yalniz yorum
    lambda p: _repo(p, sh=None),                                               # dosya yok
    lambda p: _repo(p, root_dev="bash ../outside.sh"),                         # depo disi yol
    lambda p: _without_apps(_repo(p)),                                         # uye uygulama yok
])
def test_no_signal_returns_none(tmp_path, make):
    assert csa.direct_app(_svc(), make(tmp_path)) is None


def test_other_commands_are_not_touched(tmp_path):
    repo = _repo(tmp_path)
    for cmd in ("npm run dev", "pnpm run dev && pnpm run seed", "pnpm run build", "yarn dev", "node server.js", ""):
        assert csa.direct_app(_svc(run_command=cmd), repo) is None


def test_app_without_the_script_is_not_chosen(tmp_path):
    repo = _repo(tmp_path)
    (repo / "apps/web/package.json").write_text(json.dumps({"name": "web", "scripts": {"start": "nuxt start"}}), encoding="utf-8")
    assert csa.direct_app(_svc(), repo) is None


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)


def test_container_retry_runs_the_app_without_docker(tmp_path, win):
    repo = _repo(tmp_path)
    plan = wc.plan_retry({}, DOCTOR, _svc(), repo, own_image=False)
    assert plan is not None
    run = plan[0]["run_command"]
    assert "pnpm --filter web run dev --port 8301" in run and "scripts/dev.sh" not in run
    assert "docker.sock" not in run and "/var/run" not in run


def test_container_retry_without_signal_is_identical_to_before(tmp_path, win):
    repo = _repo(tmp_path, root_dev="node server.js", sh=None)
    svc = _svc(run_command="pnpm run dev --port 8301")
    plan = wc.plan_retry({}, DOCTOR, svc, repo, own_image=False)
    assert plan is not None
    assert plan[0] == node_pm.containerize_node_service(svc, repo, 24, pre="")


@pytest.mark.parametrize("root_dev", ["node server.js", "tsx watch src/index.ts", "pnpm --filter web run dev", "nx serve app",
                                      "nuxt dev", "turbo run dev", "bash -c 'node server.js'"])
def test_ordinary_node_dev_scripts_stay_untouched(tmp_path, root_dev):
    """Node basarilari (kok betik bash dosyasi degil; compose'u betik zinciri degil kendisi acar) degismez."""
    assert csa.direct_app(_svc(), _repo(tmp_path, root_dev=root_dev)) is None
