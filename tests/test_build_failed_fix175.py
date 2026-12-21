"""Fix #175: Windows'ta NASM/Perl isteyen crate'ler (aws-lc-sys, openssl-src) varsa ve Docker varsa Rust konteynerde derlenir."""
import pytest
from backend.services import polyglot

TOML = '[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n'


def _repo(tmp_path, lock):
    (tmp_path / "Cargo.toml").write_text(TOML, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    if lock is not None:
        (tmp_path / "Cargo.lock").write_text(lock, encoding="utf-8")
    return tmp_path


def _which(monkeypatch, docker=True):
    have = {"cargo": "/bin/cargo", **({"docker": "/bin/docker"} if docker else {})}
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: have.get(n))


@pytest.mark.parametrize("crate", ["aws-lc-sys", "openssl-src"])
def test_tool_crate_with_docker_goes_container(tmp_path, monkeypatch, crate):
    monkeypatch.setattr(polyglot.os, "name", "nt")
    _which(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, f'[[package]]\nname = "{crate}"\nversion = "1"\n'), 9000, [], [])
    assert info.framework == "rust_docker"


def test_tool_crate_without_docker_stays_local(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.os, "name", "nt")
    _which(monkeypatch, docker=False)
    info = polyglot.analyze_polyglot(_repo(tmp_path, '[[package]]\nname = "aws-lc-sys"\n'), 9000, [], [])
    assert info.framework == "rust"


def test_tool_crate_on_posix_stays_local(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.os, "name", "posix")  # yalniz _needs_linux cagrilir (pathlib bozulmasin)
    _which(monkeypatch)
    repo = _repo(tmp_path, '[[package]]\nname = "aws-lc-sys"\n')
    assert not polyglot._needs_linux(repo, {"framework": "rust"})


@pytest.mark.parametrize("lock", [None, '[[package]]\nname = "axum"\n'])
def test_unaffected_project_command_unchanged(tmp_path, monkeypatch, lock):
    monkeypatch.setattr(polyglot.os, "name", "nt")
    _which(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, lock), 9000, [], [])
    assert info.framework == "rust"
    assert info.run_command == "PORT=9000 cargo run"
    assert not polyglot._needs_linux(tmp_path, {"framework": "rust"})
