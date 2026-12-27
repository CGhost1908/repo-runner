"""Fix #921: Dockerfile'in kopyalamadigi depo dosyasi (ChurtLabs/FlintTrade d7921a4)."""
import asyncio
import subprocess

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import dockerfile_missing_copy as mc

BUILD = "docker build -t rr_flinttrade ."
DOCKERFILE = "FROM rust:1 AS builder\nWORKDIR /src\nCOPY crates/ crates/\nRUN cargo build \\\n    --release\nFROM debian\nWORKDIR /app\n"
DATA = "packages/core/data"


def _log(path):
    return [f"$ {BUILD}", f"#28 32.67 error: couldn't read `{path}`: No such file or directory (os error 2)",
            "   3 |     COPY crates/ crates/", "   4 | >>> RUN cargo build \\", "   5 | >>>     --release"]


GOOD = f"crates/core/src/../../../{DATA}/charges.json"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / DATA).mkdir(parents=True)
    (root / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    (root / DATA / "charges.json").write_text("{}", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    (root / ".env").write_text("GIZLI=1", encoding="utf-8")
    return root


def test_folder_is_copied_right_before_the_failed_step(repo, tmp_path):
    run = {}
    out, folders = mc.plan_retry(run, _log(GOOD), {"install_command": BUILD}, repo, tmp_path / "rr")
    copy = tmp_path / "rr" / "rr_flinttrade" / "Dockerfile"
    assert folders == [DATA] and out["install_command"] == f'docker build -t rr_flinttrade -f "{copy.as_posix()}" .'
    assert copy.read_text(encoding="utf-8").splitlines()[2:5] == [
        "COPY crates/ crates/", f'COPY ["{DATA}", "/src/{DATA}"]', "RUN cargo build \\"]
    assert (repo / "Dockerfile").read_text(encoding="utf-8") == DOCKERFILE
    assert mc.plan_retry(run, _log(GOOD), {"install_command": BUILD}, repo, tmp_path / "rr") is None


@pytest.mark.parametrize("path", ["crates/core/yok.json", "../../etc/passwd", ".env", "/etc/hosts"])
def test_absent_outside_or_untracked_files_change_nothing(repo, tmp_path, path):
    assert mc.plan_retry({}, _log(path), {"install_command": BUILD}, repo, tmp_path / "rr") is None


def test_unknown_workdir_changes_nothing(repo, tmp_path):
    (repo / "Dockerfile").write_text(DOCKERFILE.replace("/src", "$HOME/src"), encoding="utf-8")
    assert mc.plan_retry({}, _log(GOOD), {"install_command": BUILD}, repo, tmp_path / "rr") is None


def test_failed_build_is_repeated_with_the_copy(repo, tmp_path, monkeypatch):
    installs = []

    def install(folder, command, log, run_id=""):
        installs.append(command)
        for line in _log(GOOD)[1:]:
            log(line)
        return False

    monkeypatch.setattr(mc.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: repo)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", install)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"g": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    svc = ServiceConfig(id="backend", role="backend", name="s", framework="dockerfile", working_dir=".",
                        install_command=BUILD, run_command="docker run --rm -p 8301:5003 rr_flinttrade", port=8301)
    asyncio.run(routes._execute_pipeline("g", RunRequest(port=8301, services=[svc])))
    assert installs[0] == BUILD and len(installs) == 2 and " -f " in installs[1], runs["g"]["logs"]
