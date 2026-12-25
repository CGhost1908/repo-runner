"""Fix #460: Windows'ta bulunmayan POSIX modulu (`fcntl` ...) ile dusen Python uygulamasi resmi Linux imajinda denenir.

Kanit (gunlukler): therealpan__scout__da6ee34, DerRobin99__smart-drink-fridge__4c82c13, steponeerror__ip-radar__c6fcbf4.
Surec/Docker/ag yok.
"""
import asyncio
import shlex

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import dockerfile_facts, windows_container as wc
from backend.services.pkg_resources_dep import container_step

SCOUT = ['  File "C:\\Users\\X\\ws\\scout\\app\\archivio.py", line 8, in <module>', "    import fcntl",
         "ModuleNotFoundError: No module named 'fcntl'",
         "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
FRIDGE_DOCKERFILE = """# syntax=docker/dockerfile:1
FROM python:3.11-slim AS builder
RUN apt-get update && apt-get install -y \\
    gcc \\
    libpcsclite-dev \\
    && rm -rf /var/lib/apt/lists/*
FROM python:3.11-slim
RUN apt-get update && apt-get install -y \\
    libzbar0 \\
    # yorum satiri
    pcscd=1.9.* \\
    && rm -rf /var/lib/apt/lists/*
"""
SVC = {"framework": "flask", "install_command": "pip install -r requirements.txt",
       "run_command": "flask --app app.py run --host=0.0.0.0 --port=8315", "port": 8315, "working_dir": "."}


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)


def test_real_log_lines_are_the_signature():
    assert wc.windows_signature(SCOUT) == wc.Signature("posix_module", "#460")
    assert wc.windows_signature(["ModuleNotFoundError: No module named 'gradio'"]) is None
    assert wc.windows_signature(["    import fcntl"]) is None


def test_dockerfile_facts():
    lines = dockerfile_facts._logical_lines(FRIDGE_DOCKERFILE)
    assert any("libzbar0" in ln and "pcscd" in ln for ln in lines)


def test_container_uses_repo_declared_packages_and_python(win, tmp_path):
    (tmp_path / "Dockerfile").write_text(FRIDGE_DOCKERFILE, encoding="utf-8")
    out, _ = wc.plan_retry({}, SCOUT, SVC, tmp_path)
    cmd = out["run_command"]
    assert " python:3.11 sh -c " in cmd and out["framework"] == "flask_docker"
    assert "--no-install-recommends gcc libpcsclite-dev libzbar0 pcscd ||" in cmd
    assert f"pip install -r requirements.txt && {container_step()} && flask --app app.py run --host=0.0.0.0 --port=8315" in cmd
    assert "$p" in shlex.split(cmd)[-1]                      # kabuk degiskeni konteyner sh'ina ulasir


def test_without_dockerfile_the_working_venv_version_is_used(win, tmp_path):
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "pyvenv.cfg").write_text("home = C:\\py\nversion_info = 3.14.2\n", encoding="utf-8")
    cmd = wc.plan_retry({}, SCOUT, SVC, tmp_path)[0]["run_command"]
    assert " python:3.14 sh -c " in cmd and "apt-get" not in cmd


def test_dockerfile_version_outside_requires_python_is_not_used(win, tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM python:3.9\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname="a"\nrequires-python=">=3.12"\n', encoding="utf-8")
    assert " python:3.13 sh -c " in wc.plan_retry({}, SCOUT, SVC, tmp_path)[0]["run_command"]


@pytest.mark.parametrize("text,ver", [
    ("ARG PYTHON_IMAGE=python:3.10-slim-bookworm@sha256:abc\nFROM ${PYTHON_IMAGE} AS runtime\n", "3.10"),
    ("FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS b\nFROM python:3.14-slim-bookworm\n", "3.14"),
    ("FROM node:22\n", None), ("FROM python:3\n", None), ("FROM myorg/cpython:3.9\n", None),
])
def test_python_version_from_dockerfile(tmp_path, text, ver):
    (tmp_path / "Dockerfile").write_text(text, encoding="utf-8")
    assert dockerfile_facts.python_version(tmp_path) == ver


def test_route_helper_is_wired(win, tmp_path, monkeypatch):
    seen = []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    routes.active_runs["t460"] = {"status": StatusEnum.RUNNING, "logs": list(SCOUT), "port": 8315}
    stack = type("S", (), {k: SVC[k] for k in ("framework", "install_command", "run_command")})()
    try:
        ok = asyncio.run(routes._try_container_retry("t460", RunRequest(port=8315), tmp_path, tmp_path, stack, lambda m: None))
    finally:
        routes.active_runs.pop("t460", None)
    assert ok is True and seen[0].services[0].run_command.startswith("docker run")
