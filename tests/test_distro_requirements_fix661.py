"""Fix #661: dagitim makinesinin `pip freeze` listesi kapsayicida da kurulur (exa-studio/ApiVault 9ba21b4.log:2087)."""
import time

import pytest

from backend.services import distro_requirements as dr
from backend.services import node_pm, windows_container as wc

FREEZE = ("asgiref==3.7.2\nbackports.zoneinfo==0.2.1\ndbus-python==1.2.16\ndistro-info===0.23ubuntu1\nDjango==4.2.3\n"
          "python-apt==2.0.1+ubuntu0.20.4.1\nunattended-upgrades==0.1\nuvicorn[standard]>=0.20,<1  # sunucu\n")
GDAL = "django.core.exceptions.ImproperlyConfigured: Could not find the GDAL library (tried \"gdal306\")"


def _install(tmp_path, text, command="pip install -r requirements.txt"):
    (tmp_path / "requirements.txt").write_text(text, encoding="utf-8")
    return dr.container_install(command, tmp_path)


def test_container_retry_skips_distro_lines_and_keeps_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda name: "docker")
    (tmp_path / "requirements.txt").write_text(FREEZE, encoding="utf-8")
    svc = {"id": "backend", "port": 8301, "framework": "django", "working_dir": ".",
           "install_command": "pip install -r requirements.txt", "run_command": "python backend/manage.py runserver 0.0.0.0:8301"}
    out, sig = wc.plan_service_retry({}, [GDAL], svc, tmp_path)
    cmd = out["run_command"]
    assert sig.family == "geo_library" and "-r requirements.txt" not in cmd
    wanted = "'asgiref==3.7.2' 'backports.zoneinfo==0.2.1' 'Django==4.2.3' 'uvicorn[standard]>=0.20,<1'"
    assert f"pip install --prefer-binary {wanted} || (for r in {wanted}; do" in cmd
    assert "0.23ubuntu1" not in cmd and "python-apt==" not in cmd and cmd.count('"') == 4
    assert cmd.endswith('&& python backend/manage.py runserver 0.0.0.0:8301"')
    assert (tmp_path / "requirements.txt").read_text(encoding="utf-8") == FREEZE


@pytest.mark.parametrize("line, distro", [
    ("distro-info===0.23ubuntu1", True), ("python-apt==2.0.1+ubuntu0.20.4.1", True), ("x==1.2+dfsg", True),
    ("x==1.0-0ubuntu3", True), ("x==3.1+deb12u1", True), ("x==2.4~bpo11", True),
    ("torch==2.1.0+cu121", False), ("Django==4.2.3", False), ("debugpy==1.8.0", False), ("ubuntu-tool==1.0", False),
])
def test_distro_version_is_recognised(line, distro):
    assert dr.has_distro_version(line) is distro


@pytest.mark.parametrize("text", [
    "Django==4.2.3\nrequests\n",                                      # dagitim satiri yok
    "distro-info===0.23ubuntu1\n-r base.txt\nDjango\n",               # ic ice dosya
    "distro-info===0.23ubuntu1\nfoo==1; python_version < '3.9'\n",    # kosul
    "distro-info===0.23ubuntu1\nx @ https://example.com/x.whl\n",
    "distro-info===0.23ubuntu1\nfoo==1$(id)\n",
    "distro-info===0.23ubuntu1\n",
])
def test_other_files_keep_the_original_command(tmp_path, text):
    assert _install(tmp_path, text) == "pip install -r requirements.txt"


def test_extra_packages_stay_and_paths_outside_are_ignored(tmp_path):
    assert "'Django' 'uvicorn'" in _install(tmp_path, "dbus-python==1\nDjango\n", "pip install -r requirements.txt uvicorn")
    assert dr.container_install("pip install -r ../requirements.txt", tmp_path) == "pip install -r ../requirements.txt"


def test_long_line_is_read_quickly(tmp_path):
    start = time.perf_counter()
    _install(tmp_path, "a.-" * 20_000 + "!\n" + "a==" + "1." * 20_000 + "$\n")
    assert time.perf_counter() - start < 2
