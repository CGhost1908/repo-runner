"""Fix #192: bindgen/clang-sys kullanan Rust projeleri konteynerde libclang-dev kurar (rari, qarax)."""
import pytest

from backend.services import polyglot


def _project(tmp_path, lock: str):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    if lock is not None:
        (tmp_path / "Cargo.lock").write_text(lock, encoding="utf-8")


def _analyze(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert info.framework == "rust_docker"
    return info


@pytest.mark.parametrize("crate", ["bindgen", "clang-sys"])
def test_libclang_installed_before_build(tmp_path, monkeypatch, crate):
    _project(tmp_path, f'[[package]]\nname = "{crate}"\nversion = "0.72.1"\n')
    info = _analyze(tmp_path, monkeypatch)
    assert "apt-get install -y --no-install-recommends libclang-dev" in info.run_command
    assert info.run_command.index("libclang-dev") < info.run_command.index("cargo build")
    assert polyglot.RUST_LIBCLANG_NOTE in info.detected_files


def test_other_rust_projects_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, '[[package]]\nname = "serde"\nversion = "1.0.0"\n')
    info = _analyze(tmp_path, monkeypatch)
    assert "libclang" not in info.run_command and "apt-get" not in info.run_command


def test_no_lockfile_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, None)
    assert "apt-get" not in _analyze(tmp_path, monkeypatch).run_command


def test_prelude_has_no_double_quotes():
    assert '"' not in polyglot.RUST_LIBCLANG_PRELUDE and "$" not in polyglot.RUST_LIBCLANG_PRELUDE


def test_name_substring_does_not_match(tmp_path):
    _project(tmp_path, '[[package]]\nname = "bindgen-cli-helper"\nversion = "1.0.0"\n')
    assert polyglot._rust_needs_libclang(tmp_path) is False
