"""Fix #145: Docker'daki Rust derlemesi hata ayiklama bilgisi ve artimli onbellek uretmez."""
from backend.services import polyglot


def test_rust_docker_run_has_lean_env(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n',
                                         encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert info.framework == "rust_docker"
    for e in polyglot.RUST_LEAN_ENV:
        assert f"-e {e} " in info.run_command
