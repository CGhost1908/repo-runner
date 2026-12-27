"""Fix #169: algilama asamasi cokmeleri (cargo workspace "." uyesi, cp1252'de None git stderr)."""
import logging
import subprocess
import sys

import pytest

from backend.config import Settings
from backend.services.detector import StackDetector
from backend.services.repo_manager import RepoManager

ROOT = '[package]\nname = "app-server"\nversion = "0.1.0"\n[dependencies]\nactix-web = "4"\n'


def _rust_repo(tmp_path, workspace):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "Cargo.toml").write_text(ROOT + workspace, encoding="utf-8")
    for d, name in (("src", None), ("crates/tool/src", "tool")):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
        if name:
            (tmp_path / "crates/tool/Cargo.toml").write_text(
                f'[package]\nname = "{name}"\nversion = "0.1.0"\n', encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8000)


def _failed(info):
    return any(str(n).startswith("algilanamadi") for n in info.detected_files)


@pytest.mark.parametrize("members,key", [
    ('[".", "crates/tool"]', "members"),
    ('["", "crates/tool"]', "members"),
    ('["/abs/*", "crates/tool"]', "members"),
    ('[1, "crates/tool"]', "members"),
    ('["/abs/*"]', "default-members"),
])
def test_unusable_workspace_patterns_do_not_crash(tmp_path, members, key):
    info = _rust_repo(tmp_path, f"[workspace]\n{key} = {members}\n")
    assert not _failed(info)
    assert info.framework.startswith("rust")


def test_dot_member_does_not_change_result(tmp_path):
    with_dot = _rust_repo(tmp_path / "a", '[workspace]\nmembers = [".", "crates/tool"]\n')
    without = _rust_repo(tmp_path / "b", '[workspace]\nmembers = ["crates/tool"]\n')
    assert (with_dot.framework, with_dot.run_command, with_dot.install_command) == (
        without.framework, without.run_command, without.install_command)


@pytest.mark.parametrize("name", ["Cargo.toml", "hugo.toml", "package.json", "pyproject.toml"])
@pytest.mark.parametrize("content", [b"", b"\xef\xbb\xbf", b"[[[ {bozuk"])
def test_empty_or_broken_config(tmp_path, name, content):
    (tmp_path / name).write_bytes(content)
    assert not _failed(StackDetector().analyze(tmp_path, port=8000))


def test_detector_error_is_logged_not_raised(tmp_path, monkeypatch, caplog):
    def boom(self, repo_dir, port=8000):
        raise ValueError("Unacceptable pattern: '.'")

    monkeypatch.setattr(StackDetector, "_analyze_raw", boom)
    with caplog.at_level(logging.ERROR):
        info = StackDetector().analyze(tmp_path, port=8000)
    assert (info.framework, info.run_command, info.is_standard) == ("unknown", None, False)
    assert _failed(info)
    assert any(r.exc_info for r in caplog.records)


def _fake_git(monkeypatch, script):
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: real_run([sys.executable, "-c", script], **kw))


@pytest.mark.parametrize("script,expected", [
    # 0x81/0x8d cp1252'de tanimsiz; "中" UTF-8'de e4 b8 ad, "́" cc 81
    ("import sys; sys.stderr.buffer.write('invalid path \\u4e2d\\u0301'.encode()); sys.exit(128)", "invalid path"),
    ("import sys; sys.stderr.buffer.write(b'\\x81\\x8d bad'); sys.exit(128)", "bad"),
    ("import sys; sys.exit(128)", "Git clone failed"),
])
def test_clone_failure_with_undecodable_stderr(tmp_path, monkeypatch, script, expected):
    manager = RepoManager(Settings(workspace_dir=tmp_path))
    monkeypatch.setattr(manager, "_check_free_space", lambda: None)
    _fake_git(monkeypatch, script)
    with pytest.raises(RuntimeError, match=expected):
        manager._clone_repo("https://github.com/example/blog")
