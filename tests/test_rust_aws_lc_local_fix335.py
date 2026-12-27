"""Fix #335: aws-lc-sys >= 0.37 (cmake kurulu) yerelde NASM'siz derlenir; #175 yalniz eski/okunamayan surumleri konteynere gonderir."""
import pytest
from backend.services import polyglot

TOML = '[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n'


def _repo(tmp_path, lock):
    (tmp_path / "Cargo.toml").write_text(TOML, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    (tmp_path / "Cargo.lock").write_text(lock, encoding="utf-8")
    return tmp_path


def _env(monkeypatch, cmake=True):
    have = {"cargo": "/bin/cargo", "docker": "/bin/docker", **({"cmake": "/bin/cmake"} if cmake else {})}
    monkeypatch.setattr(polyglot.os, "name", "nt")
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: have.get(n))


def _pkg(name, version):
    return f'[[package]]\nname = "{name}"\nversion = "{version}"\n\n'


def test_new_aws_lc_sys_with_cmake_stays_local(tmp_path, monkeypatch):
    _env(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, _pkg("aws-lc-sys", "0.37.1")), 9000, [], [])
    assert info.framework == "rust"
    assert info.run_command == "PORT=9000 cargo run"


@pytest.mark.parametrize("lock", [
    _pkg("aws-lc-sys", "0.20.1"),                                   # taban altinda
    _pkg("aws-lc-sys", "0.37.1") + _pkg("aws-lc-sys", "0.12.0"),    # biri taban altinda
    _pkg("aws-lc-sys", "unreadable"),                               # okunamayan surum
    _pkg("aws-lc-sys", "0.37.1") + _pkg("openssl-src", "300.0.0"),  # perl isteyen crate de var
    _pkg("aws-lc-sys", "0.37.1") + _pkg("tikv-jemalloc-sys", "0.5.0"),  # Unix-only crate
])
def test_other_cases_keep_container(tmp_path, monkeypatch, lock):
    _env(monkeypatch)
    info = polyglot.analyze_polyglot(_repo(tmp_path, lock), 9000, [], [])
    assert info.framework == "rust_docker"


def test_new_aws_lc_sys_without_cmake_keeps_container(tmp_path, monkeypatch):
    _env(monkeypatch, cmake=False)
    info = polyglot.analyze_polyglot(_repo(tmp_path, _pkg("aws-lc-sys", "0.37.1")), 9000, [], [])
    assert info.framework == "rust_docker"
