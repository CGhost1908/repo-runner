"""Fix #293: `std::env::var("X_BIND")` + loopback varsayilani (dinotty tarzi) clap'siz da bind env olarak taninir."""
from pathlib import Path

from backend.services import polyglot

ENV_VAR = '''use std::net::{IpAddr, Ipv4Addr};
fn parse_bind() -> IpAddr {
    let env = std::env::var("MYAPP_BIND").ok();
    env.as_deref().and_then(|v| v.parse().ok()).unwrap_or(IpAddr::V4(Ipv4Addr::LOCALHOST))
}
fn main() {}
'''
GATED = ENV_VAR + '''fn guard() {
    if !parse_bind().is_loopback() { eprintln!("refusing to start: no auth token. Set MYAPP_TOKEN"); std::process::exit(2); }
}
'''


def _rust(tmp_path: Path, src: str) -> Path:
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
    (tmp_path / "src" / "main.rs").write_text(src, encoding="utf-8")
    return tmp_path


def test_env_var_bind_with_localhost_fallback_is_found(tmp_path):
    assert polyglot._rust_bind_env(_rust(tmp_path, ENV_VAR)) == "MYAPP_BIND"


def test_token_gated_env_var_bind_is_still_left_alone(tmp_path):
    assert polyglot._rust_bind_env(_rust(tmp_path, GATED)) is None


def test_env_var_without_loopback_default_or_with_non_bind_name_is_ignored(tmp_path):
    no_default = ENV_VAR.replace("Ipv4Addr::LOCALHOST", "Ipv4Addr::UNSPECIFIED")
    assert polyglot._rust_bind_env(_rust(tmp_path / "a", no_default)) is None
    other = ENV_VAR.replace("MYAPP_BIND", "MYAPP_TOKEN")
    assert polyglot._rust_bind_env(_rust(tmp_path / "b", other)) is None
    db = ENV_VAR.replace("MYAPP_BIND", "DATABASE_HOST")
    assert polyglot._rust_bind_env(_rust(tmp_path / "c", db)) is None
