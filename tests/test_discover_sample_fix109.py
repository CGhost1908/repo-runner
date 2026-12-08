"""Tests for Fix #109: incomplete-clone marker handling in tools/discover_sample.py."""
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services.repo_manager import INCOMPLETE_CLONE_MARKER

_ROOT = Path(__file__).resolve().parent.parent
_DISCOVER_TOOL = _ROOT / "tools" / "discover_sample.py"
_SNAPSHOT_TOOL = _ROOT / "tools" / "detect_snapshot.py"


def _load_tool(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def discover_mod():
    mod = _load_tool("discover_sample_fix109_under_test", _DISCOVER_TOOL)
    yield mod
    sys.modules.pop("discover_sample_fix109_under_test", None)


@pytest.fixture(scope="module")
def snapshot_mod():
    mod = _load_tool("detect_snapshot_fix109_under_test", _SNAPSHOT_TOOL)
    yield mod
    sys.modules.pop("detect_snapshot_fix109_under_test", None)


def test_successful_clone_leaves_no_marker_and_cleans_stale_marker(discover_mod, tmp_path, monkeypatch):
    dest = tmp_path / "ok-repo"

    def fake_run(cmd, **_kwargs):
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        (dest / "README.md").write_text("ok\n", encoding="utf-8")
        # Simulate a stale/leftover marker present when git clone finishes with 0
        (dest / INCOMPLETE_CLONE_MARKER).write_text("stale\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    err = discover_mod._clone_repo("https://github.com/org/ok-repo", dest, timeout_s=30)
    assert err is None
    assert (dest / ".git").is_dir()
    assert not (dest / INCOMPLETE_CLONE_MARKER).exists()


def test_nonzero_returncode_with_partial_git_writes_marker(discover_mod, tmp_path, monkeypatch):
    dest = tmp_path / "partial-repo"

    def fake_run(cmd, **_kwargs):
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(
            returncode=128,
            stdout="",
            stderr="fatal: early EOF\nfatal: index-pack failed\n",
        )

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    err = discover_mod._clone_repo("https://github.com/org/partial-repo", dest, timeout_s=30)
    assert err is not None and "index-pack failed" in err
    marker = dest / INCOMPLETE_CLONE_MARKER
    assert marker.exists()
    note = marker.read_text(encoding="utf-8")
    assert "128" in note and "index-pack failed" in note


def test_timeout_with_partial_git_writes_marker(discover_mod, tmp_path, monkeypatch):
    dest = tmp_path / "slow-repo"

    def fake_run(cmd, **kwargs):
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 15))

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    err = discover_mod._clone_repo("https://github.com/org/slow-repo", dest, timeout_s=15)
    assert err is not None and "timeout" in err
    marker = dest / INCOMPLETE_CLONE_MARKER
    assert marker.exists()
    note = marker.read_text(encoding="utf-8")
    assert "timeout" in note and "15s" in note


def test_failure_without_dest_dir_does_not_crash_or_create_empty_dir(discover_mod, tmp_path, monkeypatch):
    dest = tmp_path / "missing-dest"

    def fake_run(cmd, **_kwargs):
        return SimpleNamespace(returncode=128, stdout="", stderr="fatal: repository not found\n")

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    err = discover_mod._clone_repo("https://github.com/org/missing-dest", dest, timeout_s=30)
    assert err is not None and "repository not found" in err
    assert not dest.exists()


def test_detect_snapshot_skips_marked_incomplete_clone(discover_mod, snapshot_mod, tmp_path, monkeypatch):
    dest = tmp_path / "clones" / "broken-repo"

    def fake_run(cmd, **_kwargs):
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=128, stdout="", stderr="fatal: checkout failed\n")

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    err = discover_mod._clone_repo("https://github.com/org/broken-repo", dest, timeout_s=30)
    assert err is not None
    assert (dest / INCOMPLETE_CLONE_MARKER).exists()

    rec = snapshot_mod.snapshot_repo(dest, root_label="clones")
    assert rec["durum"] == "atlandı"
    assert rec["framework"] is None
    assert INCOMPLETE_CLONE_MARKER in (rec["hata"] or "")


def test_preexisting_marker_is_rejected_without_cloning_or_deleting_files(discover_mod, tmp_path, monkeypatch):
    dest = tmp_path / "already-incomplete"
    (dest / ".git").mkdir(parents=True)
    keep_file = dest / "keep.txt"
    keep_file.write_text("preserve me\n", encoding="utf-8")
    marker = dest / INCOMPLETE_CLONE_MARKER
    marker.write_text("previous failure\n", encoding="utf-8")

    called = False

    def fake_run(cmd, **_kwargs):
        nonlocal called
        called = True
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    err = discover_mod._clone_repo("https://github.com/org/already-incomplete", dest, timeout_s=30)
    assert err is not None and INCOMPLETE_CLONE_MARKER in err
    assert not called
    assert keep_file.read_text(encoding="utf-8") == "preserve me\n"
    assert marker.exists()


def test_oserror_when_marker_write_fails_is_swallowed(discover_mod, tmp_path, monkeypatch):
    dest = tmp_path / "oserr-repo"
    dest.mkdir(parents=True)

    def fake_run(cmd, **_kwargs):
        raise OSError("git binary missing")

    def failing_write_text(self, *args, **kwargs):
        raise OSError("read-only filesystem")

    monkeypatch.setattr(discover_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(Path, "write_text", failing_write_text)
    err = discover_mod._clone_repo("https://github.com/org/oserr-repo", dest, timeout_s=30)
    assert err is not None and "git binary missing" in err
