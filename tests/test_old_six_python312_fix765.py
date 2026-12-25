"""Fix #765: Python 3.12+ ortaminda `six.moves`i ice aktaramayan eski six yukseltilir (exa-studio/ApiVault). Docker calismaz.

backend/requirements.txt:65 `six==1.14.0`; backend.log [249f9a4b] :3658 `Successfully installed six-1.14.0`,
:3819 `from six.moves import http_client`, :3820 `ModuleNotFoundError: No module named 'six.moves'` (python3.12).
"""
import shutil
import subprocess

import pytest

from backend.services import command_risk, pkg_resources_dep as dep
from backend.services.env_manager import EnvManager

SH = shutil.which("sh") or shutil.which("sh", path="C:/Program Files/Git/bin")
OLD = "class _SixMetaPathImporter(object):\n    def find_module(self, fullname, path=None):\n        return None\n"
NEW = OLD + "\n    def find_spec(self, fullname, path, target=None):\n        return None\n"


def _venv(tmp_path, version, six):
    venv = tmp_path / ".venv"
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(version, encoding="utf-8")
    if six:
        (venv / "Lib" / "site-packages" / "six.py").write_text(six, encoding="utf-8")
    return venv / "Scripts" / "python.exe"


@pytest.mark.parametrize("version, six, wanted", [
    ("home = C:/py\nversion = 3.12.4\n", OLD, True),
    ("home = C:/py\nversion_info = 3.14.0\n", OLD, True),
    ("version = 3.11.9\n", OLD, False),
    ("version = 3.12.4\n", NEW, False),
    ("version = 3.12.4\n", "", False),
    ("home = C:/py\n", OLD, False),
], ids=["3.12", "uv-3.14", "3.11", "yeni-six", "six-yok", "surum-bilinmiyor"])
def test_local_install_upgrades_only_a_broken_six(tmp_path, monkeypatch, version, six, wanted):
    python, commands, manager = _venv(tmp_path, version, six), [], EnvManager()
    monkeypatch.setattr(manager, "_run_pip_cmd", lambda cmd, *a, **k: commands.append(cmd) or 0)
    manager._install_undeclared_imports(tmp_path, python)
    assert any("six>=1.16" in c for c in commands) is wanted


@pytest.mark.skipif(SH is None, reason="sh yok")
@pytest.mark.parametrize("folder, six, wanted", [
    ("python3.12", OLD, True), ("python3.14", OLD, True), ("python3.11", OLD, False), ("python3.9", OLD, False),
    ("python3.12", NEW, False), ("python3.12", "", False)])
@pytest.mark.parametrize("pip_code", [0, 1])
def test_container_step_in_a_real_shell(tmp_path, folder, six, wanted, pip_code):
    site = tmp_path / "lib" / folder / "site-packages"
    site.mkdir(parents=True)
    if six:
        (site / "six.py").write_text(six, encoding="utf-8", newline="\n")
    script = f"pip() {{ echo PIP $*; return {pip_code}; }}; true && {dep.container_step('lib')} && echo BASLADI"
    out = subprocess.run([SH, "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=30).stdout
    assert ("PIP install six>=1.16" in out) is wanted and out.count("PIP") == int(wanted)
    assert out.rstrip().endswith("BASLADI") and ("UYARI" in out) is (wanted and pip_code == 1)


def test_step_needs_no_double_quote_and_no_approval():
    step = dep.container_step()
    assert "six>=1.16" in step and '"' not in step
    assert not command_risk.gate([f'docker run --rm python:3.12 sh -c "{step}"'], [])
