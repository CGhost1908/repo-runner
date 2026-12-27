"""Fix #462: GDAL/GEOS kitapligi olmayan GeoDjango; Fix #463: Windows mutlak yolunun ESM adresi sanilmasi.

Kanit: letsrevel__revel-backend__551180a.log ve exa-studio__ApiVault__47a9ef5.log satirlari. Surec/Docker/ag yok.
"""
import json
from types import SimpleNamespace

import asyncio

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import node_pm, windows_container as wc

GDAL = ["    raise ImproperlyConfigured(",
        'django.core.exceptions.ImproperlyConfigured: Could not find the GDAL library (tried "gdal310", "gdal309"). Is GDAL '
        "installed? If it is, try setting GDAL_LIBRARY_PATH in your settings."]
ESM = [" ERROR  [worker reload] [worker init] Only URLs with a scheme in: file, data, and node are supported by the default "
       "ESM loader. On Windows, absolute paths must be valid file:// URLs. Received protocol 'c:'"]
SVC = {"framework": "django", "install_command": "pip install .", "run_command": "python src/manage.py runserver 0.0.0.0:8301",
       "port": 8301, "working_dir": "."}


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)


def test_signatures_from_real_logs():
    assert wc.windows_signature(GDAL) == wc.Signature("geo_library", "#462")
    assert wc.windows_signature(ESM) == wc.Signature("esm_drive_path", "#463")


def test_geo_container_installs_documented_and_repo_packages(win, tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM python:3.14-slim-bookworm\nRUN apt-get install -y libmagic1 gdal-bin\n",
                                         encoding="utf-8")
    cmd = wc.plan_retry({}, GDAL, SVC, tmp_path)[0]["run_command"]
    assert " python:3.14 sh -c " in cmd and "binutils libproj-dev gdal-bin libmagic1" in cmd


def test_esm_error_moves_node_service(win, tmp_path, monkeypatch):
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "scripts": {"dev": "nuxt dev"}}), encoding="utf-8")
    svc = {**SVC, "framework": "node", "install_command": "npm install", "run_command": "npm run dev"}
    assert " node:24 sh -c " in wc.plan_retry({}, ESM, svc, tmp_path)[0]["run_command"]


def test_only_geo_error_retries_a_living_process():
    assert wc.retryable_while_alive({}, GDAL) is True
    assert wc.retryable_while_alive({wc.RETRY_KEY: "geo_library"}, GDAL) is False
    assert wc.retryable_while_alive({}, ESM) is False and wc.retryable_while_alive({}, []) is False


def test_living_reloader_process_is_retried_by_the_pipeline(win, tmp_path, monkeypatch):
    started = []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append(cmd[0])
            for ln in GDAL if cmd[0] != "docker" else []:
                log_cb(ln)
            return SimpleNamespace(poll=lambda: None, returncode=None)

        def free_port(self, *a):
            return []

        def discover_listening_ports(self, key):
            return []

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            return started[-1] == "docker"

    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        is_standard=True, ai_requirements=None, entrypoint=None, services=[], detected_files=[],
        **{k: SVC[k] for k in ("framework", "install_command", "run_command")}))
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.env_manager, "create_venv", lambda *a, **k: None)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda *a, **k: True)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"g": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("g", RunRequest(port=8301)))
    assert started[-1] == "docker" and len(started) == 2 and runs["g"]["is_healthy"] is True
