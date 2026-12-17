"""Fix #41: containerized Rust builds pass CFLAGS/CXXFLAGS=-Wno-error when Cargo.lock has C-building crates."""
from backend.services import polyglot

NOTE = "C bağımlılığı: -Werror kapatıldı (CFLAGS=-Wno-error)"


def _lock(*names):
    return "".join(f'[[package]]\nname = "{n}"\nversion = "1.0.0"\n\n' for n in names)


def _repo(tmp_path, *crates):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}", encoding="utf-8")
    (tmp_path / "Cargo.lock").write_text(_lock("app", *crates), encoding="utf-8")
    return tmp_path


def _container(monkeypatch):
    monkeypatch.delenv("CFLAGS", raising=False)
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: "/usr/bin/docker" if t == "docker" else None)


def _local(monkeypatch):
    monkeypatch.delenv("CFLAGS", raising=False)
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.setattr(polyglot, "_needs_linux", lambda repo_dir, plan: False)


def test_sys_crate_adds_noerror_flags(tmp_path, monkeypatch):
    _container(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, "liberasurecode-sys", "libc"), 8000, [], [])
    assert info.framework == "rust_docker"
    assert "-e CFLAGS=-Wno-error -e CXXFLAGS=-Wno-error " in info.run_command
    assert info.run_command.index("CFLAGS") < info.run_command.index(" rust:")
    assert NOTE in info.detected_files


def test_cc_crate_adds_noerror_flags(tmp_path, monkeypatch):
    _container(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, "cc", "serde"), 8000, [], [])
    assert "-e CFLAGS=-Wno-error" in info.run_command
    assert "-e CXXFLAGS=-Wno-error" in info.run_command
    assert NOTE in info.detected_files


def test_pure_rust_lock_has_no_cflags(tmp_path, monkeypatch):
    _container(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, "serde", "serde_json", "ccc", "sys"), 8000, [], [])
    assert info.framework == "rust_docker"
    assert "CFLAGS" not in info.run_command
    assert NOTE not in info.detected_files
    # Default output of _containerize: only PORT plus the Fix #145 lean-build env, no C flags
    assert "-e PORT=8000 " + "".join(f"-e {e} " for e in polyglot.RUST_LEAN_ENV) + "-v " in info.run_command


def test_local_cargo_path_unchanged(tmp_path, monkeypatch):
    _local(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, "liberasurecode-sys", "cc"), 8000, [], [])
    assert info.framework == "rust"
    assert info.run_command == "PORT=8000 cargo run"
    assert "CFLAGS" not in info.run_command
    assert NOTE not in info.detected_files


def test_existing_env_cflags_not_overridden(tmp_path, monkeypatch):
    _container(monkeypatch)
    monkeypatch.setenv("CFLAGS", "-O1")
    info = polyglot.analyze_polyglot(_repo(tmp_path, "liberasurecode-sys"), 8000, [], [])
    assert "CFLAGS" not in info.run_command
    assert NOTE not in info.detected_files


def test_repo_cargo_config_cflags_not_overridden(tmp_path, monkeypatch):
    _container(monkeypatch)
    repo = _repo(tmp_path, "cc")
    (repo / ".cargo").mkdir()
    (repo / ".cargo" / "config.toml").write_text('[env]\nCFLAGS = "-O2"\n', encoding="utf-8")
    info = polyglot.analyze_polyglot(repo, 8000, [], [])
    assert "CFLAGS" not in info.run_command
    assert NOTE not in info.detected_files


def test_containerize_default_has_no_extra_env(tmp_path):
    cmd = polyglot._containerize(tmp_path, 8000, "rust:1", None, "cargo run")
    assert cmd == polyglot._containerize(tmp_path, 8000, "rust:1", None, "cargo run", ())
    assert "CFLAGS" not in cmd
