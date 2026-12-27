"""Fix #440: ana depo indi, yalniz bir alt modul alinamadi (silinmis/ozel depo) -> klon alt modulsuz kullanilir."""
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import backend.services.repo_manager as rm
from backend.config import Settings
from backend.services.project_meta import ProjectMetaManager
from backend.services.repo_manager import RepoManager
from backend.services.submodule_recovery import is_submodule_failure, strip_progress

# results.jsonl, myokoym/aozorasearch, 41ae84a
AOZORA = ("Cloning into 'C:\\Users\\Eren\\.repo-runner\\trial-ws\\aozorasearch'...\n"
          "Submodule 'aozorabunko' (git@github.com:aozorabunko/aozorabunko.git) registered for path 'aozorabunko'\n"
          "Cloning into 'C:/Users/Eren/.repo-runner/trial-ws/aozorasearch/aozorabunko'...\n"
          "remote: Repository not found.\n"
          "fatal: repository 'https://github.com/aozorabunko/aozorabunko.git/' not found\n"
          "fatal: clone of 'git@github.com:aozorabunko/aozorabunko.git' into submodule path "
          "'C:/Users/Eren/.repo-runner/trial-ws/aozorasearch/aozorabunko' failed\n")


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.email=a@b.c", "-c", "user.name=t", "-c", "protocol.file.allow=always",
                    *args], cwd=cwd, check=True, capture_output=True)


def _repo(path: Path, name: str) -> Path:
    path.mkdir()
    _git(path, "init", "-q")
    (path / name).write_text("x\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "i")
    return path


@pytest.fixture
def ws(monkeypatch, tmp_path):
    mb = 1024 * 1024
    monkeypatch.setattr(rm.shutil, "disk_usage", lambda _p: SimpleNamespace(total=1000 * mb, used=0, free=900 * mb))
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)
    # yerel alt modul klonuna izin (yalniz test): clone_env var olan GIT_CONFIG_* girdilerini korur
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    out = tmp_path / "ws"
    out.mkdir()
    return out


def _clone(ws, origin):
    return RepoManager(Settings(workspace_dir=ws))._clone_locked(
        str(origin), "r", "o", "https://github.com/o/r", ws / "r")


def test_real_log_is_recognised():
    assert is_submodule_failure(AOZORA)
    assert not is_submodule_failure("remote: Repository not found.\nfatal: repository 'https://github.com/o/r/' not found")


def test_missing_submodule_keeps_main_repo_and_other_submodules(ws, tmp_path):
    good, gone = _repo(tmp_path / "good", "lib.txt"), _repo(tmp_path / "gone", "secret.txt")
    main = _repo(tmp_path / "main", "app.py")
    _git(main, "submodule", "add", "-q", str(gone), "a-gone")
    _git(main, "submodule", "add", "-q", str(good), "b-good")
    _git(main, "commit", "-q", "-m", "subs")
    rm._rmtree_readonly_safe(gone)

    out = _clone(ws, main)

    assert (out / "app.py").is_file() and (out / "b-good" / "lib.txt").is_file()
    assert not (out / rm.INCOMPLETE_CLONE_MARKER).exists()
    assert ProjectMetaManager.get_meta(out)["missing_submodules"] == ["a-gone"]


def test_missing_main_repo_still_fails(ws, tmp_path):
    with pytest.raises(RuntimeError, match="Git clone failed"):
        _clone(ws, tmp_path / "nope")


def test_progress_lines_do_not_hide_the_cause():
    text = "Cloning into 'x'...\nUpdating files:  13% (637/4684)\rUpdating files:  14% (656/4684)\nfatal: boom\n"
    assert strip_progress(text) == "Cloning into 'x'...\nfatal: boom"


def test_failed_clone_message_has_no_progress(ws, monkeypatch):
    err = "Cloning into 'x'...\n" + "".join(f"Updating files:  {i}% ({i}/100)\n" for i in range(100)) + "fatal: boom\n"
    monkeypatch.setattr(rm.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=128, stdout="", stderr=err))
    with pytest.raises(RuntimeError) as exc:
        _clone(ws, "https://github.com/o/r")
    assert "fatal: boom" in str(exc.value) and "Updating files" not in str(exc.value)
