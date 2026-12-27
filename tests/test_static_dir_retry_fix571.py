"""Fix #571: starlette StaticFiles'in istedigi, depo icindeki eksik klasor olusturulur (gunluk: cozmo-companion 4c206d0)."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import log_dir_retry as ldr

SVC = {"framework": "python", "install_command": "pip install -r requirements.txt", "run_command": "python run.py",
       "working_dir": "."}


def _lines(path):
    return ['  File "C:\\ws\\.venv\\Lib\\site-packages\\starlette\\staticfiles.py", line 57, in __init__',
            """    raise RuntimeError(f"Directory '{directory}' does not exist")""",
            f"RuntimeError: Directory '{path}' does not exist",
            "[ERROR] Application process exited unexpectedly (Exit code: 1)."]


def test_missing_folder_inside_the_repo_is_created(tmp_path):
    run = {}
    out, made = ldr.plan_retry(run, _lines(tmp_path / "photos"), SVC, tmp_path)
    assert made == tmp_path / "photos" and made.is_dir() and out["run_command"] == SVC["run_command"]
    assert ldr.plan_retry(run, _lines(tmp_path / "photos"), SVC, tmp_path) is None


def test_relative_folder_belongs_to_the_working_directory(tmp_path):
    (tmp_path / "api").mkdir()
    assert ldr.plan_retry({}, _lines("uploads"), {**SVC, "working_dir": "api"}, tmp_path)[1] == tmp_path / "api" / "uploads"


def test_each_missing_folder_gets_a_turn_but_the_count_is_bounded(tmp_path):
    run = {}
    names = [f"d{i}" for i in range(ldr.MAX_STATIC_DIRS + 1)]
    assert [ldr.plan_retry(run, _lines(tmp_path / n), SVC, tmp_path) is not None for n in names] == [True] * ldr.MAX_STATIC_DIRS + [False]


@pytest.mark.parametrize("make", [lambda r: r.parent / "photos", lambda r: "../photos", lambda r: r / "a" / "b", lambda r: r,
                                  lambda r: r / "dist", lambda r: r / "frontend" / "build"])
def test_outside_nested_or_build_output_folders_are_left_alone(tmp_path, make):
    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    before = sorted(tmp_path.rglob("*"))
    assert ldr.plan_retry({}, _lines(make(repo)), SVC, repo) is None
    assert sorted(tmp_path.rglob("*")) == before


def test_the_exit_chain_reruns_the_same_command(tmp_path, monkeypatch):
    ran, logs = [], []

    async def pipeline(run_id, req):
        ran.append(req.services[0].run_command)

    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(routes, "active_runs", {"c": {"status": StatusEnum.RUNNING, "logs": _lines(tmp_path / "photos")}})
    info = SimpleNamespace(framework="python", install_command=None, run_command="python run.py", entrypoint="run.py")
    assert asyncio.run(routes._retry_after_exit("c", RunRequest(port=8301), tmp_path, tmp_path, info, logs.append)) is True
    assert ran == ["python run.py"] and (tmp_path / "photos").is_dir() and "photos" in logs[-1]
