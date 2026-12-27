"""Rust CLI araclari kapsam disi siniflamasi testleri (Fix #60). Ag/Docker/canli calistirma yok."""
from pathlib import Path

from backend.services import polyglot
from backend.services.polyglot import _rust_cli_reason, analyze_polyglot


def _mk_rust_repo(tmp_path: Path, cargo_toml: str, files: dict[str, str]) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "Cargo.toml").write_text(cargo_toml, encoding="utf-8")
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


def _force_cargo_tool(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/cargo" if cmd == "cargo" else None)


def test_clap_cli_classified_as_cli(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "mycli"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4.5"\n',
        {"src/main.rs": "fn main() { println!(\"hello\"); }\n"},
    )
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "cli"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert any("clap" in f for f in info.detected_files)


def test_structopt_and_argh_cli_classified_as_cli(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo_so = _mk_rust_repo(
        tmp_path / "so",
        '[package]\nname = "socli"\nversion = "0.1.0"\n\n[dependencies]\nstructopt = "0.3"\n',
        {"src/main.rs": "fn main() {}\n"},
    )
    info_so = analyze_polyglot(repo_so, 8000, ["Cargo.toml"], [])
    assert info_so is not None
    assert info_so.framework == "cli"
    assert any("structopt" in f for f in info_so.detected_files)

    repo_argh = _mk_rust_repo(
        tmp_path / "argh",
        '[package]\nname = "arghcli"\nversion = "0.1.0"\n\n[dependencies]\nargh = "0.1"\n',
        {"src/main.rs": "fn main() {}\n"},
    )
    info_argh = analyze_polyglot(repo_argh, 8000, ["Cargo.toml"], [])
    assert info_argh is not None
    assert info_argh.framework == "cli"
    assert any("argh" in f for f in info_argh.detected_files)


def test_clap_plus_axum_hybrid_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "hybrid"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4.5"\naxum = "0.7"\n',
        {"src/main.rs": "fn main() {}\n"},
    )
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"
    assert len(info.services) == 1


def test_clap_plus_tcplistener_bind_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "sockcli"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4.5"\n',
        {"src/main.rs": 'use std::net::TcpListener;\nfn main() { let _ = TcpListener::bind("0.0.0.0:8080"); }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"
    assert len(info.services) == 1


def test_actix_web_or_rocket_server_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo_actix = _mk_rust_repo(
        tmp_path / "actix",
        '[package]\nname = "websvc"\nversion = "0.1.0"\n\n[dependencies]\nactix-web = "4"\n',
        {"src/main.rs": "use actix_web::HttpServer;\nfn main() { let _ = HttpServer::new; }\n"},
    )
    info_actix = analyze_polyglot(repo_actix, 8000, ["Cargo.toml"], [])
    assert info_actix is not None
    assert info_actix.framework == "rust"

    repo_rocket = _mk_rust_repo(
        tmp_path / "rocket",
        '[package]\nname = "rsvc"\nversion = "0.1.0"\n\n[dependencies]\nrocket = "0.5"\n',
        {"src/main.rs": "fn main() { let _ = rocket::build(); }\n"},
    )
    info_rocket = analyze_polyglot(repo_rocket, 8000, ["Cargo.toml"], [])
    assert info_rocket is not None
    assert info_rocket.framework == "rust"


def test_pure_library_not_misclassified_as_cli(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "mylib"\nversion = "0.1.0"\n\n[dependencies]\nserde = "1.0"\n',
        {"src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n"},
    )
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    # Fix #125: binary hedefi olmayan crate'te `cargo run` her zaman duser; CLI degil, kutuphane sinifi
    assert info.framework == "library"


def test_empty_or_malformed_cargo_toml_safe(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo_empty = _mk_rust_repo(tmp_path / "empty", "", {"src/main.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo_empty) is None
    info_empty = analyze_polyglot(repo_empty, 8000, ["Cargo.toml"], [])
    assert info_empty is not None
    assert info_empty.framework == "rust"

    repo_bad = _mk_rust_repo(tmp_path / "bad", "[[[not valid toml", {"src/main.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo_bad) is None
    info_bad = analyze_polyglot(repo_bad, 8000, ["Cargo.toml"], [])
    assert info_bad is not None
    assert info_bad.framework == "rust"


def test_workspace_members_with_server_crate_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[workspace]\nmembers = ["crates/*"]\n',
        {
            "crates/cli/Cargo.toml": '[package]\nname = "my-cli"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4"\n',
            "crates/cli/src/main.rs": "fn main() {}\n",
            "crates/server/Cargo.toml": '[package]\nname = "my-server"\nversion = "0.1.0"\n\n[dependencies]\nfibers_http_server = "0.2"\n',
            "crates/server/src/main.rs": "fn main() {}\n",
        },
    )
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"


def test_clap_with_dockerfile_expose_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "clidaemon"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4.5"\n',
        {
            "src/main.rs": "fn main() {}\n",
            "Dockerfile": "FROM rust:1\nEXPOSE 8080\nCMD [\"clidaemon\"]\n",
        },
    )
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"
