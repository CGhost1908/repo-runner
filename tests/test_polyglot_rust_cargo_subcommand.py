"""Rust cargo-* alt komutu, rustc_driver CLI sinyali ve README tam binary eslesmesi testleri (Fix #70). Ag/Docker/canli calistirma yok."""
from pathlib import Path

from backend.services import polyglot
from backend.services.polyglot import _plan, _rust_cli_reason, analyze_polyglot
from backend.services.readme_args import readme_cli_args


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


def test_cargo_subcommand_bin_is_cli_and_ignores_other_readme_bin(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "x"\nversion = "0.1.0"\n\n[[bin]]\nname = "cargo-x"\npath = "src/main.rs"\n',
        {
            "src/main.rs": "fn main() {}\n",
            "README.md": "# x\n\n```terminal\nx-driver --flag foo.rs\n```\n",
        },
    )
    plan = _plan(repo, 8000)
    assert plan is not None
    assert "foo.rs" not in plan["run"]

    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "cli"
    assert info.run_command is None
    assert any("Fix #70: cargo alt komutu / rustc sürücüsü binary'si (cargo-x) CLI sayıldı" in f for f in info.detected_files)


def test_rustc_driver_import_with_non_cargo_bin_is_cli(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "mydriver"\nversion = "0.1.0"\n\n[[bin]]\nname = "mydriver"\npath = "src/driver.rs"\n',
        {"src/driver.rs": "extern crate rustc_driver;\nfn main() {}\n"},
    )
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "cli"
    assert any("Fix #70:" in f and "mydriver" in f for f in info.detected_files)


def test_cargo_subcommand_plus_axum_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "cargo-x"\nversion = "0.1.0"\n\n[[bin]]\nname = "cargo-x"\npath = "src/main.rs"\n\n[dependencies]\naxum = "0.7"\n',
        {"src/main.rs": "fn main() {}\n"},
    )
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"


def test_cargo_subcommand_plus_tcplistener_bind_stays_rust(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package]\nname = "cargo-x"\nversion = "0.1.0"\n\n[[bin]]\nname = "cargo-x"\npath = "src/main.rs"\n',
        {"src/main.rs": 'use std::net::TcpListener;\nfn main() { let _ = TcpListener::bind("0.0.0.0:8080"); }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"


def test_mixed_cargo_subcommand_and_server_bin_gives_no_cli_decision(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        (
            '[package]\nname = "mixed"\nversion = "0.1.0"\n\n'
            '[[bin]]\nname = "cargo-x"\npath = "src/cli.rs"\n\n'
            '[[bin]]\nname = "server"\npath = "src/server.rs"\n'
        ),
        {"src/cli.rs": "fn main() {}\n", "src/server.rs": "fn main() {}\n"},
    )
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None
    assert info.framework == "rust"


def test_readme_exact_binary_match_attaches_args(tmp_path):
    (tmp_path / "README.md").write_text("# mytool\n\n```sh\nmytool --port 3000\n```\n", encoding="utf-8")
    assert readme_cli_args(tmp_path, ["mytool"], port=8000) == "--port 8000"


def test_readme_different_or_prefix_binary_does_not_attach_args(tmp_path):
    (tmp_path / "README.md").write_text(
        "# mytool\n\n```sh\nother-bin --flag\nmytool-extra --nope\n```\n",
        encoding="utf-8",
    )
    assert readme_cli_args(tmp_path, ["mytool"]) == ""


def test_readme_cargo_subcommand_syntax_matches_cargo_bin(tmp_path):
    (tmp_path / "README.md").write_text("# x\n\n```sh\ncargo x -p example -- --no-deps\n```\n", encoding="utf-8")
    assert readme_cli_args(tmp_path, ["cargo-x"]) == "-p example -- --no-deps"


def test_multi_bin_plan_does_not_leak_driver_readme_args_to_cargo_bin(tmp_path):
    repo = _mk_rust_repo(
        tmp_path,
        (
            '[package]\nname = "clippy"\nversion = "0.1.0"\n\n'
            '[[bin]]\nname = "cargo-clippy"\npath = "src/main.rs"\n\n'
            '[[bin]]\nname = "clippy-driver"\npath = "src/driver.rs"\n'
        ),
        {
            "src/main.rs": "fn main() {}\n",
            "src/driver.rs": "fn main() {}\n",
            "README.md": "# clippy\n\n```terminal\nclippy-driver --edition 2018 -Cpanic=abort foo.rs\n```\n",
        },
    )
    plan = _plan(repo, 8000)
    assert plan is not None
    assert plan["run"] == "cargo run -p clippy --bin cargo-clippy"
    assert "foo.rs" not in plan["run"]


def test_broken_cargo_toml_no_crash(tmp_path, monkeypatch):
    _force_cargo_tool(monkeypatch)
    repo = _mk_rust_repo(
        tmp_path,
        '[package\nname = "broken"\n[[bin]]\nname = 123\n',
        {"src/main.rs": "fn main() {}\n"},
    )
    assert _rust_cli_reason(repo) is None
    assert readme_cli_args(repo, ["broken"]) == ""
    _plan(repo, 8000)
