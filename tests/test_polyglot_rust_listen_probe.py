"""Fix #71 (tuono): kutuphane uyesindeki dinleme kodu ve CLI'nin port musaitlik yoklamasi
(TcpListener::bind sonucu yalniz hata denetimi) Rust sunucu sinyali sayilmaz. Ag/Docker yok."""
from pathlib import Path

from backend.services import polyglot
from backend.services.polyglot import _rust_cli_reason, analyze_polyglot

WS = '[workspace]\nmembers = ["crates/*"]\n'
CLI_TOML = '[package]\nname = "my-cli"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4"\n'
LIB_TOML = '[package]\nname = "my-lib"\nversion = "0.1.0"\n\n[dependencies]\nserde = "1"\n'

PROBE_MAIN = """use std::net::TcpListener;
fn main() {
    let addr = "127.0.0.1:3000";
    if TcpListener::bind(addr).is_err() { std::process::exit(1) }
}
"""
TUONO_PROBE = """pub fn check_server_availability(host: &str, port: u16) {
    let rust_listener =
        std::net::TcpListener::bind(format!("{}:{}", host, port));

    if let Err(_e) = rust_listener {
        eprintln!("Error: Failed to bind to port {}", port);
        std::process::exit(1);
    }
}
"""
LIB_SERVE = """pub async fn start(app: Router) {
    let listener = tokio::net::TcpListener::bind("0.0.0.0:3000").await.expect("bind");
    axum::serve(listener, app).await.expect("serve");
}
"""


def _mk(tmp_path: Path, files: dict) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    return tmp_path


def _cargo(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/cargo" if cmd == "cargo" else None)


def _ws(tmp_path: Path, **over) -> Path:
    files = {
        "Cargo.toml": WS,
        "crates/cli/Cargo.toml": CLI_TOML,
        "crates/cli/src/main.rs": PROBE_MAIN,
        "crates/lib/Cargo.toml": LIB_TOML,
        "crates/lib/src/server.rs": LIB_SERVE,
    }
    files.update(over)
    return _mk(tmp_path, files)


def test_tuono_like_probe_and_lib_serve_is_cli(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path)
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "cli"
    assert info.run_command is None
    notes = " ".join(info.detected_files)
    assert ("Fix #71: crates/cli/src/main.rs içindeki TcpListener::bind yalnız port müsaitlik denetimi, "
            "sunucu sinyali sayılmadı") in notes
    assert "Fix #71: crates/lib/src/server.rs" in notes and "kütüphane üyesi" in notes


def test_tuono_let_then_if_let_err_probe_is_cli(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/app.rs": TUONO_PROBE,
                            "crates/cli/src/main.rs": "fn main() {}\n"})
    reason = _rust_cli_reason(repo)
    assert reason is not None and "crates/cli/src/app.rs" in reason


def test_binary_member_incoming_loop_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": (
        "fn main() -> std::io::Result<()> {\n    let l = std::net::TcpListener::bind(a)?;\n"
        "    for s in l.incoming() { drop(s); }\n    Ok(())\n}\n")})
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "rust"


def test_binary_member_axum_serve_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": (
        "async fn main() { let listener = make().await; axum::serve(listener, app).await.unwrap(); }\n")})
    assert _rust_cli_reason(repo) is None


def test_lib_serve_plus_binary_listen_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": (
        'fn main() { let l = std::net::TcpListener::bind("0.0.0.0:1").unwrap(); serve_on(l); }\n')})
    assert _rust_cli_reason(repo) is None


def test_single_package_lib_serve_unchanged(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _mk(tmp_path, {
        "Cargo.toml": CLI_TOML,
        "src/lib.rs": LIB_SERVE,
        "src/main.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "rust"


def test_probe_with_accept_in_same_file_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": PROBE_MAIN + (
        "fn run(l: std::net::TcpListener) { let (_s, _a) = l.accept().unwrap(); }\n")})
    assert _rust_cli_reason(repo) is None


def test_mixed_probe_and_plain_bind_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": PROBE_MAIN + (
        'fn keep() -> std::net::TcpListener { std::net::TcpListener::bind("0.0.0.0:2").unwrap() }\n')})
    assert _rust_cli_reason(repo) is None


def test_probe_with_other_server_pattern_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": PROBE_MAIN + "fn r() { rocket::build(); }\n"})
    assert _rust_cli_reason(repo) is None


def test_let_binding_used_otherwise_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{"crates/cli/src/main.rs": (
        'fn main() { let l = std::net::TcpListener::bind("0.0.0.0:3");\n'
        "    if let Err(_e) = l { return; }\n    keep(l);\n}\n")})
    assert _rust_cli_reason(repo) is None


def test_broken_rs_does_not_crash(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _ws(tmp_path, **{
        "crates/cli/src/main.rs": b"\xff\xfe fn main() { if TcpListener::bind((((\n",
        "crates/cli/src/odd.rs": 'fn x() { if TcpListener::bind("(((").is_err() {} }\n'})
    reason = _rust_cli_reason(repo)  # cokmemeli; dengesiz bind emin olunamadigindan sunucu sayilir
    assert reason is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework in {"rust", "cli"}
