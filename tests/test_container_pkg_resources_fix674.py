"""Fix #674: kapsayicida de `pkg_resources` isteyen paket icin uyumlu setuptools kurulur
(exa-studio/ApiVault 95366e3.log:3393-3394 `rest_framework_simplejwt/__init__.py`, python:3.12 imaji). Aginsiz tmp_path testi."""
import pytest

from backend.services import pkg_resources_dep as dep
from backend.services import windows_container as wc

GDAL = "django.core.exceptions.ImproperlyConfigured: Could not find the GDAL library (tried \"gdal306\")"
PIP = "pip install -r requirements.txt"
PLAIN = "Django==4.2.3\ndjangorestframework==3.14.0\ngunicorn==20.1.0\n"


def _svc(tmp_path, text, install=PIP):
    (tmp_path / "requirements.txt").write_text(text, encoding="utf-8")
    return {"id": "backend", "port": 8301, "framework": "django", "working_dir": ".", "install_command": install,
            "run_command": "python manage.py runserver 0.0.0.0:8301"}


def _plan(tmp_path, monkeypatch, text, install=PIP):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda name: "docker")
    return wc.plan_service_retry({}, [GDAL], _svc(tmp_path, text, install), tmp_path)[0]["run_command"]


@pytest.mark.parametrize("text", [
    "Django==4.2.3\ndjangorestframework-simplejwt==5.2.2\n", "drf_yasg==1.21.7\n", "Drf.Yasg>=1\n",
    "# yorum\nDjango\ndjangorestframework_simplejwt[crypto]==5.2.2  # jwt\n",
])
def test_container_install_pins_setuptools_when_a_known_user_is_listed(tmp_path, text):
    _svc(tmp_path, text)
    out = dep.container_install(PIP, PIP, tmp_path)
    assert out == f"{PIP} && pip install -q 'setuptools<81'"


def test_without_signal_the_command_is_byte_identical(tmp_path):
    _svc(tmp_path, PLAIN)
    assert dep.container_install(PIP, PIP, tmp_path) == PIP
    assert dep.container_install("pip3 install -r requirements.txt", "pip3 install -r requirements.txt", tmp_path) == "pip3 install -r requirements.txt"
    assert dep.container_install(None, None, tmp_path) is None


@pytest.mark.parametrize("original", ["uv pip install -r requirements.txt", "pip install -r ../requirements.txt",
                                      "pip install -r missing.txt", "pip install django-simplejwt", "pip install -e ."])
def test_other_command_shapes_are_untouched(tmp_path, original):
    _svc(tmp_path, "djangorestframework-simplejwt==5.2.2\n")
    assert dep.container_install(original, original, tmp_path) == original


def test_comment_or_option_lines_do_not_count(tmp_path):
    _svc(tmp_path, "# drf-yasg\n-r drf-yasg.txt\nDjango\n")
    assert dep.container_install(PIP, PIP, tmp_path) == PIP


def test_container_command_gains_one_single_quoted_step_and_keeps_the_rest(tmp_path, monkeypatch):
    plain = _plan(tmp_path, monkeypatch, PLAIN)
    with_sig = _plan(tmp_path, monkeypatch, PLAIN + "djangorestframework-simplejwt==5.2.2\n")
    assert "setuptools" not in plain and plain.count('"') == with_sig.count('"') == 4
    assert "pip install -r requirements.txt && pip install -q 'setuptools<81' && python manage.py runserver" in with_sig
    assert with_sig.count("setuptools<81") == 1


def test_successful_django_and_python_container_shapes_stay_identical(tmp_path, monkeypatch):
    # sinyalsiz dosyada komut, #674 oncesi uretimle birebir ayni: setuptools adimi yok, kurulum `pip install -r` olarak kalir
    django = _plan(tmp_path, monkeypatch, PLAIN)
    assert "pip install -r requirements.txt && python manage.py runserver 0.0.0.0:8301" in django
    monkeypatch.setattr(dep, "container_install", lambda install, original, folder: install)
    assert _plan(tmp_path, monkeypatch, PLAIN) == django
    python = _plan(tmp_path, monkeypatch, "flask==3.0\nrequests\n", "pip install -r requirements.txt")
    assert "setuptools" not in python


def test_repo_requirements_file_is_never_modified(tmp_path, monkeypatch):
    text = PLAIN + "drf-yasg==1.21.7\n"
    _plan(tmp_path, monkeypatch, text)
    assert (tmp_path / "requirements.txt").read_text(encoding="utf-8") == text
