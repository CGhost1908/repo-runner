"""Fix #301: prost-build kullanan Rust projeleri konteynerde protobuf-compiler kurar (qarax)."""
import pytest

from backend.services import polyglot


def _project(tmp_path, lock):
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


def test_protoc_installed_before_build(tmp_path, monkeypatch):
    _project(tmp_path, '[[package]]\nname = "prost-build"\nversion = "0.14.1"\n')
    info = _analyze(tmp_path, monkeypatch)
    assert "apt-get install -y --no-install-recommends protobuf-compiler" in info.run_command
    assert info.run_command.index("protobuf-compiler") < info.run_command.index("cargo build")
    assert polyglot.RUST_PROTOC_NOTE in info.detected_files


@pytest.mark.parametrize("bundled", ["protoc-bin-vendored", "protobuf-src", "protoc-prebuilt"])
def test_bundled_protoc_crate_means_no_apt(tmp_path, monkeypatch, bundled):
    _project(tmp_path, f'[[package]]\nname = "prost-build"\nversion = "0.14.1"\n\n[[package]]\nname = "{bundled}"\nversion = "1.0.0"\n')
    assert "protobuf-compiler" not in _analyze(tmp_path, monkeypatch).run_command


def test_libclang_and_protoc_both_installed(tmp_path, monkeypatch):
    _project(tmp_path, '[[package]]\nname = "bindgen"\nversion = "0.72.1"\n\n[[package]]\nname = "prost-build"\nversion = "0.14.1"\n')
    run = _analyze(tmp_path, monkeypatch).run_command
    assert "libclang-dev" in run and "protobuf-compiler" in run


def test_other_rust_projects_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, '[[package]]\nname = "serde"\nversion = "1.0.0"\n')
    info = _analyze(tmp_path, monkeypatch)
    assert "protobuf" not in info.run_command and "apt-get" not in info.run_command


def test_no_lockfile_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, None)
    assert "apt-get" not in _analyze(tmp_path, monkeypatch).run_command


def test_prelude_has_no_double_quotes():
    assert '"' not in polyglot.RUST_PROTOC_PRELUDE and "$" not in polyglot.RUST_PROTOC_PRELUDE


def test_name_substring_does_not_match(tmp_path):
    _project(tmp_path, '[[package]]\nname = "prost-build-helper"\nversion = "1.0.0"\n')
    assert polyglot._rust_needs_protoc(tmp_path) is False
