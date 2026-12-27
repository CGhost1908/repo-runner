"""Fix #666: eksik `pkg_resources` kapsayici kurulumunda da tamamlanir (exa-studio/ApiVault 95366e3.log:3393). Docker calismaz."""
import shlex
import shutil
import subprocess

import pytest

from backend.services import command_risk, pkg_resources_dep as dep, windows_container as wc

GDAL = "django.core.exceptions.ImproperlyConfigured: Could not find the GDAL library (tried \"gdal306\")"
SIMPLEJWT = "from pkg_resources import DistributionNotFound, get_distribution\n"
RUN = "python manage.py runserver 0.0.0.0:8301"
SH = shutil.which("sh") or shutil.which("sh", path="C:/Program Files/Git/bin")


def _plan(tmp_path, monkeypatch, requirements, install):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda _name: "docker")
    (tmp_path / "requirements.txt").write_text(requirements, encoding="utf-8")
    svc = {"id": "backend", "port": 8301, "framework": "django", "working_dir": ".", "install_command": install, "run_command": RUN}
    return wc.plan_service_retry({}, [GDAL], svc, tmp_path)[0]["run_command"]


@pytest.mark.parametrize("requirements", ["Django==4.2.3\n", "Django==4.2.3\ndistro-info===0.23ubuntu1\n"], ids=["duz", "fix661"])
def test_step_runs_between_install_and_start(tmp_path, monkeypatch, requirements):
    cmd = _plan(tmp_path, monkeypatch, requirements, "pip install -r requirements.txt")
    script = shlex.split(cmd)[-1]
    assert script.endswith(f" && {dep.container_step()} && {RUN}") and script.count("Fix #666") == 1
    assert not command_risk.gate([cmd], [])


def test_uv_install_is_left_alone(tmp_path, monkeypatch):
    assert "Fix #666" not in _plan(tmp_path, monkeypatch, "Django\n", "uv sync")


@pytest.mark.skipif(SH is None, reason="sh yok")
@pytest.mark.parametrize("files, installs", [
    ({"rest_framework_simplejwt/__init__.py": SIMPLEJWT}, True),
    ({"drf_yasg/__init__.py": "# coding=utf-8\n\nfrom pkg_resources import DistributionNotFound, get_distribution\n"}, True),
    ({"single.py": "import os\nimport pkg_resources\n"}, True),
    ({"rest_framework_simplejwt/__init__.py": SIMPLEJWT, "pkg_resources/__init__.py": ""}, False),
    ({"a/__init__.py": "try:\n    import pkg_resources\nexcept ImportError:\n    pass\n"}, False),
    ({"a/__init__.py": "import pkg_resources_like\n"}, False),
    ({"setuptools/__init__.py": "import pkg_resources\n"}, False),
    ({"b/__init__.py": ""}, False),
], ids=["simplejwt", "drf-yasg", "tek-dosya", "modul-var", "istege-bagli", "benzer-ad", "setuptools", "isteyen-yok"])
@pytest.mark.parametrize("pip_code", [0, 1])
def test_real_shell_installs_only_when_needed_and_never_stops(tmp_path, files, installs, pip_code):
    for rel, text in files.items():
        path = tmp_path / "lib" / "python3.12" / "site-packages" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    script = f"pip() {{ echo PIP $*; return {pip_code}; }}; true && {dep.container_step('lib')} && echo BASLADI"
    out = subprocess.run([SH, "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=30).stdout
    assert ("PIP install setuptools<81" in out) is installs and out.count("PIP") == int(installs)
    assert out.rstrip().endswith("BASLADI") and ("UYARI" in out) is (installs and pip_code == 1)
