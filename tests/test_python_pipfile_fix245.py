"""Fix #245: paket olmayan Python uygulamasinda pyproject.toml bagimlilik tasimiyorsa Pipfile.lock / Pipfile kullanilir.

(rodlukas/UP-admin: pyproject.toml yalniz [tool.black]; bagimliliklar Pipfile'da; `pip install .` flat-layout
hatasiyla dusuyordu.) Surec cagrilari sahtedir; ag kullanilmaz.
"""
import json

import pytest

from backend.services.env_manager import _pipfile_dependencies
from tests.test_python_flat_layout_fix152 import (PROJ, _assert_unchanged, _setup, _write)

TOOL_ONLY = "[tool.black]\nline-length = 100\n"
PIPFILE = '''[[source]]
name = "pypi"
url = "https://pypi.org/simple"
verify_ssl = true

[packages]
django = "~=6.1.4"
requests = "*"
sentry-sdk = {extras = ["django"], version = "~=3.0.2"}
"psycopg2-binary" = {version = ">=2.9", markers = "sys_platform != 'win32'"}

[dev-packages]
black = "~=26.12.0"
'''


def _lock(default):
    return json.dumps({"_meta": {}, "default": default, "develop": {"black": {"version": "==1.0"}}})


def test_pipfile_packages_are_installed_instead_of_pip_install_dot(tmp_path, monkeypatch):
    h, repo = _setup(tmp_path, monkeypatch, TOOL_ONLY)
    _write(repo / "Pipfile", PIPFILE)
    assert h.run() is True
    assert len(h.cmds) == 1
    cmd = h.cmds[0]
    assert cmd[1:6] == ["-m", "pip", "install", "--progress-bar", "off"]
    assert cmd[6] == "-r" and cmd[-1].endswith("repo-runner-fix152-requirements.txt")
    assert h.req_text.splitlines() == [
        "django~=6.1.4", "requests", "sentry-sdk[django]~=3.0.2", "psycopg2-binary>=2.9 ; sys_platform != 'win32'"]
    assert "black" not in h.req_text  # dev-packages kurulmaz
    assert h.hooks == ["imports", "ollama"]
    assert any("Fix #152" in l and "Pipfile" in l for l in h.logs)


def test_pipfile_lock_default_is_preferred_and_develop_is_ignored(tmp_path, monkeypatch):
    h, repo = _setup(tmp_path, monkeypatch, TOOL_ONLY)
    _write(repo / "Pipfile", PIPFILE)
    _write(repo / "Pipfile.lock", _lock({
        "django": {"version": "==6.1.4", "hashes": ["sha256:x"], "index": "pypi"},
        "sentry-sdk": {"extras": ["django"], "version": "==3.0.2", "markers": "python_version >= '3.8'"},
    }))
    assert h.run() is True
    assert h.req_text.splitlines() == ["django==6.1.4", "sentry-sdk[django]==3.0.2 ; python_version >= '3.8'"]
    assert any("Pipfile.lock" in l for l in h.logs)


def test_pyproject_dependencies_still_win_over_pipfile(tmp_path, monkeypatch):
    h, repo = _setup(tmp_path, monkeypatch, PROJ)
    _write(repo / "Pipfile", PIPFILE)
    assert h.run() is True
    assert h.req_text == "django>=5\nrequests\n"


@pytest.mark.parametrize("entry", [
    'lib = {git = "https://example.invalid/x.git", ref = "main"}',
    'lib = {path = "./vendor/lib", editable = true}',
    'lib = {version = "*", index = "private"}',
    'lib = "--index-url=https://example.invalid"',
])
def test_unsafe_pipfile_entry_keeps_current_behavior(tmp_path, monkeypatch, entry):
    h, repo = _setup(tmp_path, monkeypatch, TOOL_ONLY)
    _write(repo / "Pipfile", f"[packages]\ndjango = \"*\"\n{entry}\n")
    h.run()
    _assert_unchanged(h)
    assert any("Pipfile" in l and "çevrilemedi" in l for l in h.logs)


def test_empty_or_broken_pipfile_keeps_current_behavior(tmp_path, monkeypatch):
    h, repo = _setup(tmp_path, monkeypatch, TOOL_ONLY)
    _write(repo / "Pipfile", "[packages\nbroken")
    h.run()
    _assert_unchanged(h)
    h2, repo2 = _setup(tmp_path / "b", monkeypatch, TOOL_ONLY)
    _write(repo2 / "Pipfile", "[packages]\n")
    h2.run()
    _assert_unchanged(h2)


def test_real_package_with_pipfile_is_untouched(tmp_path, monkeypatch):
    h, repo = _setup(tmp_path, monkeypatch, TOOL_ONLY, dirs=("mypkg",))
    _write(repo / "Pipfile", PIPFILE)
    h.run()
    _assert_unchanged(h)  # tek paket: bugunku `pip install .`


def test_no_pipfile_no_pyproject_deps_is_unchanged(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, TOOL_ONLY)
    h.run()
    _assert_unchanged(h)


def test_pipfile_dependencies_helper_reasons(tmp_path):
    assert _pipfile_dependencies(tmp_path) == (None, "Pipfile'da [packages] yok", "")
    (tmp_path / "Pipfile").write_text("[packages]\na = \"==1.0\"\n", encoding="utf-8")
    assert _pipfile_dependencies(tmp_path) == (["a==1.0"], "", "Pipfile")
