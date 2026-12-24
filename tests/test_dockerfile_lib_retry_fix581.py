"""Fix #581: Dockerfile derlemesinde eksik sistem kitapligi (gunluk: shopasource 4c206d0)."""
import asyncio

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import dockerfile_lib_retry as dl

BUILD = "docker build -t rr_shopasource ."
DOCKERFILE = """# ShopASource Dockerfile
FROM python:3.13-slim

COPY requirements.txt .

RUN pip install --upgrade pip && pip --no-cache-dir install -r requirements.txt \\
    && playwright install --with-deps chrome
"""
LOG = [f"$ {BUILD}",
       "#7 58.03 /usr/local/lib/python3.13/site-packages/playwright/driver/node: error while loading shared libraries: "
       "libatomic.so.1: cannot open shared object file: No such file or directory",
       "   5 |     ", "   6 | >>> RUN pip install --upgrade pip && pip --no-cache-dir install -r requirements.txt \\",
       "   7 | >>>     && playwright install --with-deps chrome"]


def test_patched_copy_is_outside_the_repo(tmp_path):
    repo, base, run = tmp_path / "repo", tmp_path / "rr", {}
    repo.mkdir()
    (repo / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    out, packages = dl.plan_retry(run, LOG, {"install_command": BUILD}, repo, base)
    copy = base / "rr_shopasource" / "Dockerfile"
    assert packages == ["libatomic1"] and out["install_command"] == f'docker build -t rr_shopasource -f "{copy.as_posix()}" .'
    rows = copy.read_text(encoding="utf-8").splitlines()
    assert rows[1] == "FROM python:3.13-slim" and rows[2].startswith("RUN (apt-get update") and "libatomic1" in rows[2]
    assert (repo / "Dockerfile").read_text(encoding="utf-8") == DOCKERFILE and [p.name for p in repo.iterdir()] == ["Dockerfile"]
    assert dl.plan_retry(run, LOG, {"install_command": BUILD}, repo, base) is None


def test_the_step_goes_to_the_failing_stage():
    text = dl.patched("FROM node:24 AS ui\nRUN x\nFROM python:3-slim\nRUN y\n", 4, ["libgomp1"])
    assert [r.split()[0:2] for r in text.splitlines()][2:4] == [["FROM", "python:3-slim"], ["RUN", "(apt-get"]]


@pytest.mark.parametrize("lines,command", [
    ([x.replace("libatomic.so.1", "libsecret-thing.so.1") for x in LOG], BUILD), (LOG, "pip install ."), (LOG[:2], BUILD)])
def test_unknown_library_or_other_command_changes_nothing(tmp_path, lines, command):
    (tmp_path / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    assert dl.plan_retry({}, lines, {"install_command": command}, tmp_path, tmp_path / "rr") is None


def test_failed_build_is_repeated_with_the_copy(tmp_path, monkeypatch):
    (tmp_path / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    installs = []

    def install(folder, command, log, run_id=""):
        installs.append(command)
        for line in LOG[1:]:
            log(line)
        return False

    monkeypatch.setattr(dl.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", install)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"g": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    svc = ServiceConfig(id="backend", role="backend", name="s", framework="dockerfile", working_dir=".",
                        install_command=BUILD, run_command="docker run --rm -p 8301:5003 rr_shopasource", port=8301)
    asyncio.run(routes._execute_pipeline("g", RunRequest(port=8301, services=[svc])))
    assert installs[0] == BUILD and len(installs) == 2 and " -f " in installs[1], runs["g"]["logs"]
