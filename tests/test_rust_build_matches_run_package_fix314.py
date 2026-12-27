"""Fix #314: `cargo run -p X` projects build the same package/bin first, so dependencies compile once."""
from backend.services import polyglot

WS = '[workspace]\nmembers = ["srv", "lib"]\n'
SRV = '[package]\nname = "srv"\nversion = "0.1.0"\n\n[dependencies]\nactix-web = "4"\n'
LIB = '[package]\nname = "lib"\nversion = "0.1.0"\n'



def test_workspace_build_targets_run_package(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "/usr/bin/docker" if n == "docker" else None)
    (tmp_path / "Cargo.toml").write_text(WS, encoding="utf-8")
    (tmp_path / "srv" / "src").mkdir(parents=True)
    (tmp_path / "srv" / "Cargo.toml").write_text(SRV, encoding="utf-8")
    (tmp_path / "srv" / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    (tmp_path / "lib" / "src").mkdir(parents=True)
    (tmp_path / "lib" / "Cargo.toml").write_text(LIB, encoding="utf-8")
    (tmp_path / "lib" / "src" / "lib.rs").write_text("", encoding="utf-8")
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert "cargo run -p srv --bin srv" in info.run_command and "cargo build" not in info.run_command


def test_single_crate_build_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "/usr/bin/docker" if n == "docker" else None)
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert "cargo run" in info.run_command and "cargo build" not in info.run_command
