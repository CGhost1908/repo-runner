"""Fix #186: buyuk Cargo.lock'lu rust_docker derlemesinde CARGO_BUILD_JOBS sinirlanir (bellek: os error 12)."""
from backend.services import polyglot

CARGO = '[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n'


def _repo(tmp_path, packages=None):
    (tmp_path / "Cargo.toml").write_text(CARGO, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    if packages is not None:
        lock = "version = 3\n" + "".join(f'\n[[package]]\nname = "c{i}"\nversion = "1.0.0"\n' for i in range(packages))
        (tmp_path / "Cargo.lock").write_text(lock, encoding="utf-8")
    return tmp_path


def _run(path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(path, 9000, [], [])
    assert info.framework == "rust_docker"
    return info.run_command


def test_large_lock_limits_jobs(tmp_path, monkeypatch):
    cmd = _run(_repo(tmp_path, polyglot.RUST_LOW_MEM_MIN_PACKAGES), monkeypatch)
    assert f"-e {polyglot.RUST_LOW_MEM_JOBS_ENV} " in cmd


def test_small_or_missing_lock_command_unchanged(tmp_path, monkeypatch):
    small = tmp_path / "small"
    nolock = tmp_path / "nolock"
    small.mkdir()
    nolock.mkdir()
    c_small = _run(_repo(small, polyglot.RUST_LOW_MEM_MIN_PACKAGES - 1), monkeypatch)
    c_none = _run(_repo(nolock), monkeypatch)
    assert "CARGO_BUILD_JOBS" not in c_small and "CARGO_BUILD_JOBS" not in c_none
    expected_env = "".join(f"-e {e} " for e in polyglot.RUST_LEAN_ENV)
    assert expected_env + "-v " in c_small


def test_non_rust_project_unaffected(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    (tmp_path / "Cargo.lock").write_text("[[package]]\n" * 400, encoding="utf-8")
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert "CARGO_BUILD_JOBS" not in (info.run_command or "")
