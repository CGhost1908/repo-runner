"""Fix #232: clap env'li loopback varsayilani (aiwatchdogs.in) 0.0.0.0'a cevrilir; port yalniz 127.0.0.1'e yayimlanir."""
from pathlib import Path

from backend.services import polyglot

CLAP = '''use clap::Parser;
#[derive(Parser)]
struct Cli {
    /// Host IP address to bind to.
    #[arg(long, env = "AIWATCHDOGS_HOST", default_value = "127.0.0.1")]
    host: std::net::IpAddr,
}
fn main() {}
'''
TOKEN_GATED = '''fn main() {
    let bind_ip = parse_bind();
    if !bind_ip.is_loopback() { eprintln!("refusing to start: no auth token is configured. Set DINOTTY_TOKEN"); std::process::exit(2); }
}
#[arg(long, env = "DINOTTY_BIND", default_value = "127.0.0.1")]
'''


def _rust(tmp_path: Path, src: str) -> Path:
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
    (tmp_path / "src" / "main.rs").write_text(src, encoding="utf-8")
    return tmp_path


def test_clap_host_env_with_loopback_default_is_found(tmp_path):
    assert polyglot._rust_bind_env(_rust(tmp_path, CLAP)) == "AIWATCHDOGS_HOST"


def test_token_gated_bind_is_left_to_the_human(tmp_path):
    assert polyglot._rust_bind_env(_rust(tmp_path, TOKEN_GATED)) is None


def test_ambiguous_or_non_bind_env_names_are_ignored(tmp_path):
    two = CLAP + CLAP.replace("AIWATCHDOGS_HOST", "OTHER_BIND")
    assert polyglot._rust_bind_env(_rust(tmp_path / "a", two)) is None
    db = CLAP.replace("AIWATCHDOGS_HOST", "DATABASE_HOST")
    assert polyglot._rust_bind_env(_rust(tmp_path / "b", db)) is None
    assert polyglot._rust_bind_env(_rust(tmp_path / "c", "fn main() {}\n")) is None


def test_containerize_publishes_on_loopback_only_when_requested(tmp_path):
    repo = _rust(tmp_path, CLAP)
    on = polyglot._containerize(repo, 8315, "rust:1", "cargo build", "cargo run", ("AIWATCHDOGS_HOST=0.0.0.0",),
                                app_port=8000, loopback_publish=True)
    assert "-p 127.0.0.1:8315:8000 " in on and "-e AIWATCHDOGS_HOST=0.0.0.0" in on
    off = polyglot._containerize(repo, 8315, "rust:1", "cargo build", "cargo run", (), app_port=8000)
    assert "-p 8315:8000 " in off and "127.0.0.1:8315" not in off


def test_plan_gets_env_and_loopback_publish(tmp_path, monkeypatch):
    repo = _rust(tmp_path, CLAP)
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker" if n == "docker" else None)
    info = polyglot.analyze_polyglot(repo, 8315, [], [])
    cmd = info.services[0]["run_command"]
    assert "-e AIWATCHDOGS_HOST=0.0.0.0" in cmd and "-p 127.0.0.1:8315:" in cmd


def test_project_without_bind_env_keeps_exact_previous_command(tmp_path, monkeypatch):
    repo = _rust(tmp_path, "fn main() {}\n")
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker" if n == "docker" else None)
    cmd = polyglot.analyze_polyglot(repo, 8315, [], [])
    cmd = cmd.services[0]["run_command"] if cmd else ""
    assert "127.0.0.1:8315" not in cmd and "HOST=0.0.0.0" not in cmd
