"""Fix #778: pip, kaynaktan derledigi Rust/C eklentisinde Windows derleyici takimini bulamazsa (NASM, link.exe, MSVC Build
Tools) AYNI komut resmi python imajinda bir kez denenir; depo Rust istiyorsa rustup yalniz konteynerde kurulur.

Kanit (django-bolt/django-bolt 380951c.log, kayit 1335): maturin -> aws-lc-sys `NASM command not found or failed to execute`
-> `Failed building wheel for django-bolt`; windows_signature None dondurup deneme `pip_build_failed` ile bitti.
Surec/Docker/ag yok (shutil.which ve _is_windows sahte); depo tmp_path'te kurulur.
"""
import pytest

from backend.services import windows_container as wc
from backend.services.pkg_resources_dep import container_step

LOG = [
    "      warning: aws-lc-sys@0.47.0: Compilation of 'stdalign_check.c' failed",
    "      warning: aws-lc-sys@0.47.0: NASM command not found or failed to execute.",
    "      error: failed to run custom build command for `aws-lc-sys v0.47.0`",
    "      \U0001F4A5 maturin failed",
    "  ERROR: Failed building wheel for django-bolt",
    "Failed to build django-bolt",
    "error: failed-wheel-build-for-install",
    "[ERROR] Dependency installation failed!",
]
SVC = {"framework": "django", "install_command": "pip install .", "run_command": "python manage.py runserver 0.0.0.0:8301",
       "port": 8301, "working_dir": "."}
MATURIN = '[build-system]\nrequires = ["maturin>=1,<2"]\nbuild-backend = "maturin"\n[project]\nname = "a"\nrequires-python = ">=3.12,<3.14"\n'
SETUPTOOLS = '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n[project]\nname = "a"\n'


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)


def test_signature_needs_a_missing_toolchain_and_a_failed_wheel():
    assert wc.windows_signature(LOG) == wc.Signature("native_toolchain", "#778")
    assert wc.windows_signature(LOG[1:2]) is None                      # tekerlek hatasi yok
    assert wc.windows_signature(LOG[4:]) is None                       # arac takimi izi yok (saf Python derleme hatasi)
    msvc = ["error: Microsoft Visual C++ 14.0 or greater is required. Get it with Build Tools", "ERROR: Failed building wheel for x"]
    assert wc.windows_signature(msvc) == wc.Signature("native_toolchain", "#778")


def test_existing_signatures_keep_priority():
    header = ["fatal error C1083: Cannot open include file: 'a/b.h': No such file", "NASM command not found", LOG[4]]
    assert wc.windows_signature(header).family == "system_header"      # #341 once bakilir, davranis ayni


def test_rust_repo_runs_same_command_in_python_image_with_rustup(win, tmp_path):
    (tmp_path / "pyproject.toml").write_text(MATURIN, encoding="utf-8")
    out, sig = wc.plan_retry({}, LOG, SVC, tmp_path)
    cmd = out["run_command"]
    assert sig.family == "native_toolchain" and out["framework"] == "django_docker" and out["install_command"] is None
    assert " python:3.13 sh -c " in cmd                                # requires-python <3.14 -> en yuksek uyan surum
    assert "sh.rustup.rs" in cmd and cmd.index("rustup") < cmd.index("pip install")
    assert f"pip install . && {container_step()} && python manage.py runserver 0.0.0.0:8301" in cmd and "-p 8301:8301" in cmd


def test_cargo_manifest_alone_also_means_rust(win, tmp_path):
    (tmp_path / "Cargo.toml").write_text("[package]\nname = 'a'\n", encoding="utf-8")
    out, _ = wc.plan_retry({}, LOG, SVC, tmp_path)
    assert "sh.rustup.rs" in out["run_command"]


def test_python_only_repo_gets_no_rust_install(win, tmp_path):
    (tmp_path / "pyproject.toml").write_text(SETUPTOOLS, encoding="utf-8")
    out, sig = wc.plan_retry({}, LOG, SVC, tmp_path)
    assert sig.family == "native_toolchain" and "rustup" not in out["run_command"]


def test_retry_needs_windows_docker_and_is_spent_once(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text(MATURIN, encoding="utf-8")
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, LOG, SVC, tmp_path) is None               # Windows degil: davranis ayni
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker")
    run = {}
    assert wc.plan_retry(run, LOG, SVC, tmp_path) is not None and run[wc.RETRY_KEY] == "native_toolchain"
    assert wc.plan_retry(run, LOG, SVC, tmp_path) is None              # ust sinir 1
