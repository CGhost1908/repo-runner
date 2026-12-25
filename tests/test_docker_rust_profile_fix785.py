"""Fix #785: `docker build` icindeki Rust derlemesinde agir LTO kapatilir (kromatv/kroma 658a627). Docker calismaz."""
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.services import docker_rust_profile as drp
from backend.services.env_manager import EnvManager

FAST = "CARGO_PROFILE_RELEASE_LTO=off CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16 "
HEAVY = '[package]\nname = "kroma-server"\n\n[profile.release]\nopt-level = 3\nlto = true\ncodegen-units = 1\nstrip = true\n'
DOCKERFILE = """# syntax=docker/dockerfile:1
# RUN cargo build --release
FROM rust:1.100-trixie AS builder
COPY server ./server
RUN mkdir -p src && echo 'fn main() {}' > src/main.rs \\
    && cargo fetch --locked \\
    && cargo build --locked --release \\
    && rm -rf src
RUN touch src/main.rs && cargo build --locked --release
RUN --mount=type=cache,target=/x cargo install --path .
RUN time cargo build --release && echo "cargo build"
"""
SH = shutil.which("sh") or shutil.which("sh", path="C:/Program Files/Git/bin")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(drp, "copies_dir", lambda: tmp_path / "kopya")
    root = tmp_path / "repo"
    (root / "server").mkdir(parents=True)
    (root / "server" / "Cargo.toml").write_text(HEAVY, encoding="utf-8")
    (root / "server" / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    return root


TOKENS = ["docker", "build", "-t", "rr_kroma", "-f", "server/Dockerfile", "."]


def _install(repo, monkeypatch, command=" ".join(TOKENS)):
    manager, seen, logs = EnvManager(), [], []
    monkeypatch.setattr(manager, "ensure_docker_daemon", lambda _log: True)
    monkeypatch.setattr(manager, "_run_pip_cmd", lambda cmd, *a, **k: seen.append(cmd) or 0)
    assert manager.install_dependencies(repo, command, logs.append)
    return seen[0], logs


def test_image_build_uses_a_copy_with_light_release_profile(repo, monkeypatch):
    cmd, logs = _install(repo, monkeypatch)
    copy = Path(cmd[cmd.index("-f") + 1])
    assert cmd[:4] == TOKENS[:4] and cmd[-1] == "." and repo not in copy.parents
    text = copy.read_text(encoding="utf-8")
    assert text.count(FAST + "cargo build") == 2 and FAST + "cargo install" in text and FAST + "cargo fetch" not in text
    assert "time cargo build" in text and "# RUN cargo build" in text                 # degisken atamasi orada komut sayilirdi
    assert len(text.splitlines()) == len(DOCKERFILE.splitlines())                    # #581 satir numarasiyla calisir
    assert (repo / "server" / "Dockerfile").read_text(encoding="utf-8") == DOCKERFILE
    assert any("Fix #785" in line for line in logs)


@pytest.mark.parametrize("change", [
    {"server/Cargo.toml": '[package]\nname = "a"\n'},
    {"server/Cargo.toml": '[package]\nname = "a"\n[profile.release]\nlto = "thin"\n'},
    {"server/Cargo.toml": "bozuk = ["},
    {"server/Dockerfile": "FROM node:24\nRUN npm ci\n"},
    {"server/Dockerfile.dockerignore": "target\n"},
], ids=["varsayilan-profil", "thin", "okunmaz", "rust-yok", "dosyaya-ozel-dockerignore"])
def test_other_builds_are_unchanged(repo, monkeypatch, change):
    for name, text in change.items():
        (repo / name).write_text(text, encoding="utf-8")
    assert _install(repo, monkeypatch)[0] == TOKENS


def test_default_dockerfile_of_the_context_and_other_docker_commands(repo, monkeypatch):
    (repo / "server" / "Dockerfile").rename(repo / "Dockerfile")
    cmd = _install(repo, monkeypatch, "docker build -t rr_kroma .")[0]
    assert cmd[:4] == TOKENS[:4] and "-f" in cmd and cmd[-1] == "."
    assert _install(repo, monkeypatch, "docker pull redis")[0] == ["docker", "pull", "redis"]


def test_dockerfile_outside_the_repo_is_not_read(repo, monkeypatch, tmp_path):
    (tmp_path / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    tokens = ["docker", "build", "-t", "x", "-f", "../Dockerfile", "."]
    assert drp.lighten(repo, tokens, lambda _l: None) == tokens


@pytest.mark.parametrize("text, changed", [
    ("RUN \\\n  cargo build --release", True), ("RUN a && \\\n  cargo build --release", True), ("RUN (cd s; cargo install x)", True),
    ("RUN time \\\n  cargo build --release", False), ("RUN xvfb-run cargo build", False), ("RUN cargo test", False),
])
def test_only_cargo_in_command_position_is_changed(text, changed):
    assert (drp._light(text) != text) is changed


@pytest.mark.skipif(SH is None, reason="sh yok")
def test_real_shell_passes_the_profile_to_cargo():
    line = drp._light("RUN true && cargo build --release").removeprefix("RUN ")
    out = subprocess.run([SH, "-c", 'cargo() { echo "$CARGO_PROFILE_RELEASE_LTO $CARGO_PROFILE_RELEASE_CODEGEN_UNITS $*"; }; ' + line],
                         capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    assert out.strip() == "off 16 build --release"
