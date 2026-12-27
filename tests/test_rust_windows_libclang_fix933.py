"""Fix #933: Windows'ta bindgen/clang-sys isteyen Rust deposu, ana makinede libclang.dll yoksa rust_docker yoluna gider
(#192 libclang-dev on-komutu devreye girer). Ag/docker yok; yalniz tmp_path + monkeypatch."""
import os
import types

import pytest

from backend.services import polyglot

PLAN = {"framework": "rust"}


def _fake_os(monkeypatch, name, **env):
    environ = {k: v for k, v in os.environ.items() if k not in ("LIBCLANG_PATH",)}
    environ.update(env)
    monkeypatch.setattr(polyglot, "os", types.SimpleNamespace(name=name, environ=environ, pathsep=os.pathsep))


def _project(tmp_path, *crates):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    body = "".join(f'[[package]]\nname = "{c}"\nversion = "0.1.0"\n\n' for c in crates)
    (tmp_path / "Cargo.lock").write_text("version = 3\n\n" + body, encoding="utf-8")


def _which(docker=True, cargo=True):
    def which(name):
        if name == "docker":
            return "docker" if docker else None
        if name == "cargo":
            return "cargo" if cargo else None
        return None
    return which


def _no_host_clang(monkeypatch):
    monkeypatch.setattr(polyglot, "_host_has_libclang", lambda: False)


# (a) Windows + Docker + bindgen/clang-sys + ana makinede libclang yok -> konteyner
@pytest.mark.parametrize("crate", ["bindgen", "clang-sys"])
def test_windows_docker_no_host_libclang_routes_to_container(tmp_path, monkeypatch, crate):
    _project(tmp_path, "serde", crate)
    _fake_os(monkeypatch, "nt")
    _no_host_clang(monkeypatch)
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=True))
    assert polyglot._needs_linux(tmp_path, PLAN) is True


def test_analyze_produces_rust_docker_with_libclang_prelude(tmp_path, monkeypatch):
    _project(tmp_path, "bindgen")
    _fake_os(monkeypatch, "nt")
    _no_host_clang(monkeypatch)
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=True, cargo=True))
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert info.framework == "rust_docker"
    assert polyglot.RUST_LIBCLANG_PRELUDE in info.run_command
    assert info.run_command.index("libclang-dev") < info.run_command.index("cargo run")


def test_host_libclang_env_dir_keeps_local_build(tmp_path, monkeypatch):
    _project(tmp_path, "bindgen")
    llvm = tmp_path / "llvm"
    llvm.mkdir()
    (llvm / "libclang.dll").write_bytes(b"")
    _fake_os(monkeypatch, "nt", LIBCLANG_PATH=str(llvm))
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=True))
    assert polyglot._host_has_libclang() is True
    assert polyglot._needs_linux(tmp_path, PLAN) is False


def test_host_libclang_on_path_detected(tmp_path, monkeypatch):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "clang.dll").write_bytes(b"")
    _fake_os(monkeypatch, "nt", PATH=str(tmp_path / "bin"), ProgramFiles="", **{"ProgramFiles(x86)": ""})
    assert polyglot._host_has_libclang() is True


def test_invalid_libclang_path_dir_not_enough(tmp_path, monkeypatch):
    _fake_os(monkeypatch, "nt", LIBCLANG_PATH=str(tmp_path / "bos"), PATH="", ProgramFiles="", **{"ProgramFiles(x86)": ""})
    assert polyglot._host_has_libclang() is False


# (b) bindgen/clang-sys yok -> yerel Rust plani ayni
def test_no_bindgen_keeps_local_plan(tmp_path, monkeypatch):
    _project(tmp_path, "serde", "tokio", "bindgen-cli-helper")
    _fake_os(monkeypatch, "nt")
    _no_host_clang(monkeypatch)
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=True))
    assert polyglot._needs_linux(tmp_path, PLAN) is False


# (c) Docker yok veya Linux -> degismez
def test_no_docker_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, "bindgen")
    _fake_os(monkeypatch, "nt")
    _no_host_clang(monkeypatch)
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=False))
    assert polyglot._needs_linux(tmp_path, PLAN) is False


def test_linux_host_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, "bindgen")
    _fake_os(monkeypatch, "posix")
    _no_host_clang(monkeypatch)
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=True))
    assert polyglot._needs_linux(tmp_path, PLAN) is False


def test_non_rust_framework_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, "bindgen")
    _fake_os(monkeypatch, "nt")
    _no_host_clang(monkeypatch)
    monkeypatch.setattr(polyglot.shutil, "which", _which(docker=True))
    assert polyglot._needs_linux(tmp_path, {"framework": "go"}) is False
