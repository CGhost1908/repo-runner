"""Fix #817: panoyu okuyan Rust uygulamasi kullanicinin oturumunda degil, deponun Dockerfile'iyla calisir (davefx/clipboardwire)."""
import pytest

from backend.services import polyglot

DOCKERFILE = 'FROM rust:1 AS builder\nCOPY . .\nRUN cargo build --release\nFROM debian\nEXPOSE 8484\nCMD ["clipboardwire", "serve"]\n'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: f"/bin/{name}")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text(
        'fn main() { let l = std::net::TcpListener::bind("0.0.0.0:8484").unwrap(); }\n', encoding="utf-8")
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "clipboardwire"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "Cargo.lock").write_text('[[package]]\nname = "arboard"\nversion = "3.0.0"\n', encoding="utf-8")
    (tmp_path / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    return tmp_path


def test_runs_the_repo_image_instead_of_the_desktop_client(repo):
    info = polyglot.analyze_polyglot(repo, 8301, [], [])
    assert info.framework == "dockerfile" and info.run_command.startswith("docker run ")
    assert "8301:8484" in info.run_command


def test_other_rust_apps_keep_their_launch(repo):
    (repo / "Cargo.lock").write_text('[[package]]\nname = "axum"\nversion = "0.8.0"\n', encoding="utf-8")
    assert polyglot.analyze_polyglot(repo, 8301, [], []).framework == "rust"


def test_without_a_dockerfile_nothing_changes(repo):
    (repo / "Dockerfile").unlink()
    assert polyglot.analyze_polyglot(repo, 8301, [], []).framework == "rust"
