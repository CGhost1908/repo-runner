"""Fix #67: yalniz kutuphane workspace uyesindeki sunucu bagimliligi Rust CLI kararini ezmez. Ag/Docker yok."""
from pathlib import Path

from backend.services import polyglot
from backend.services.polyglot import _rust_cli_reason, analyze_polyglot

WS = '[workspace]\nmembers = ["crates/*"]\n'
CLI_TOML = '[package]\nname = "my-cli"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4"\n'
LIB_TOML = '[package]\nname = "my-lib"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.8"\ntower-http = "0.6"\n'


def _mk(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


def _cargo(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/cargo" if cmd == "cargo" else None)


def _tuono_like(tmp_path: Path, **over) -> Path:
    files = {
        "Cargo.toml": WS,
        "crates/cli/Cargo.toml": CLI_TOML,
        "crates/cli/src/main.rs": "fn main() {}\n",
        "crates/lib/Cargo.toml": LIB_TOML,
        "crates/lib/src/lib.rs": "pub fn router() {}\n",
    }
    files.update(over)
    return _mk(tmp_path, files)


def test_lib_only_member_server_dep_does_not_override_cli(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path)
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "cli"
    assert info.services == [] and info.run_command is None
    notes = " ".join(info.detected_files)
    assert "clap" in notes
    assert "Fix #67: yalnız kütüphane üyesindeki sunucu bağımlılığı (crates/lib) CLI kararını ezmedi" in notes


def test_binary_member_with_server_dep_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{
        "crates/cli/Cargo.toml": CLI_TOML + 'axum = "0.8"\n'})
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "rust"


def test_binary_member_listen_code_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{
        "crates/cli/src/main.rs": 'fn main() { let _ = std::net::TcpListener::bind("0.0.0.0:8080"); }\n'})
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "rust"


def test_lib_member_with_bin_table_and_server_dep_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{
        "crates/lib/Cargo.toml": LIB_TOML + '\n[[bin]]\nname = "srv"\npath = "src/srv.rs"\n',
        "crates/lib/src/srv.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "rust"


def test_src_bin_dir_counts_as_binary_member(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{"crates/lib/src/bin/serve.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo) is None


def test_src_bin_subdir_main_counts_as_binary_member(tmp_path, monkeypatch):
    # zebra: zebrad/src/bin/zebrad/main.rs bicimi de binary sayilir (sunucu -> rust kalir)
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{"crates/lib/src/bin/node/main.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo) is None


def test_single_package_clap_plus_axum_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _mk(tmp_path, {
        "Cargo.toml": '[package]\nname = "hy"\nversion = "0.1.0"\n\n[dependencies]\nclap = "4"\naxum = "0.8"\n',
        "src/lib.rs": "pub fn f() {}\n", "src/main.rs": "fn main() {}\n"})  # Fix #125: binary hedefi
    assert _rust_cli_reason(repo) is None
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "rust"


def test_root_workspace_dependencies_declaration_alone_does_not_override(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{"Cargo.toml": WS + '\n[workspace.dependencies]\naxum = "0.8"\n'})
    reason = _rust_cli_reason(repo)
    assert reason is not None and "[workspace.dependencies]" in reason


def test_root_package_using_server_dep_stays_rust(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{
        "Cargo.toml": '[package]\nname = "rootsrv"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.8"\n\n' + WS,
        "src/main.rs": "fn main() {}\n"})
    assert _rust_cli_reason(repo) is None


def test_broken_member_cargo_toml_no_crash(tmp_path, monkeypatch):
    _cargo(monkeypatch)
    repo = _tuono_like(tmp_path, **{"crates/lib/Cargo.toml": "[[[not valid toml"})
    reason = _rust_cli_reason(repo)
    assert reason is not None and "clap" in reason
    info = analyze_polyglot(repo, 8000, ["Cargo.toml"], [])
    assert info is not None and info.framework == "cli"
