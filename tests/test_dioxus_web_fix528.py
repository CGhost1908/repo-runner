"""Fix #528: Dioxus web paketi `dx build` ile derlenir; `cargo run` tarayici hedefini ana makinede calistirir (rust-ui/ui)."""
import pytest

from backend.services import polyglot

# rust-ui/ui Cargo.toml / Cargo.lock kesitleri
MANIFEST = '''[package]
name = "rust-ui-dioxus"
version = "0.2.0"
edition = "2024"
[dependencies]
dioxus = { version = "=0.7.9", features = ["router", "fullstack"] }
[features]
default = ["web"]
web = ["dioxus/web"]
server = ["dioxus/server"]
'''
LOCK = '[[package]]\nname = "dioxus"\nversion = "0.7.9"\n\n[[package]]\nname = "dioxus-cli-config"\nversion = "0.7.10"\n'


def _repo(path, manifest=MANIFEST, lock=LOCK, marker=True):
    (path / "Cargo.toml").write_text(manifest, encoding="utf-8")
    (path / "Cargo.lock").write_text(lock, encoding="utf-8")
    (path / "src").mkdir()
    (path / "src" / "main.rs").write_text("fn main() { dioxus::launch(App); }", encoding="utf-8")
    if marker:
        (path / "Dioxus.toml").write_text("[serve]\nport = 8080\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def docker(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: t if t in ("docker", "cargo") else None)


def test_fullstack_app_builds_with_the_locked_cli_and_runs_the_server(tmp_path):
    _repo(tmp_path)
    info = polyglot.analyze_polyglot(tmp_path, 8301, [], [])
    cmd = info.run_command
    assert info.framework == "rust_docker" and " rust:1 sh -c " in cmd and "cargo run" not in cmd
    assert "/v0.7.9/dx-$(uname -m)-unknown-linux-gnu.tar.gz" in cmd
    assert "dx build --web --debug-symbols false --fullstack --force-sequential true && IP=0.0.0.0 PORT=8301 ./target/dx/rust-ui-dioxus/debug/web/server" in cmd
    assert "-p 8301:8301" in cmd


def test_client_only_app_serves_the_built_files(tmp_path):
    _repo(tmp_path, MANIFEST.replace(', "fullstack"', "").replace('server = ["dioxus/server"]\n', ""), LOCK.replace("0.7.9", "0.6.3"))
    cmd = polyglot.analyze_polyglot(tmp_path, 8301, [], []).run_command
    assert "--fullstack" not in cmd and "http.server 8301 --directory target/dx/rust-ui-dioxus/debug/web/public" in cmd
    assert "cargo install --locked dioxus-cli --version 0.6.3" in cmd and "curl" not in cmd


@pytest.mark.parametrize("change", [
    {"manifest": MANIFEST.replace('default = ["web"]', 'default = ["desktop"]\ndesktop = ["dioxus/desktop"]')},
    {"marker": False}, {"lock": ""},
])
def test_other_rust_projects_keep_cargo_run(tmp_path, change):
    _repo(tmp_path, **change)
    assert "dx build" not in str(polyglot._plan(tmp_path, 8301)) and polyglot._plan(tmp_path, 8301)["run"].startswith("cargo run")
