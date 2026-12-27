"""Fix #911: GeoDjango + ana makinede GDAL yok -> ana makine kurulumu atlanir, dogrudan #462 kapsayici yolu.

Kanit: revel-backend cdfee33.log:9-691 (host pip), :697-763 (GDAL hatasi), :764 [RETRY], :813-3278 (ikinci pip). Ag/surec/Docker yok.
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest
from backend.services import geodjango_direct as gd, windows_container as wc

SVC_FW = "django"


def _repo(tmp_path, settings_text):
    pkg = tmp_path / "proj" / "settings"
    pkg.mkdir(parents=True)
    (pkg / "base.py").write_text(settings_text, encoding="utf-8")
    return tmp_path


GIS = 'INSTALLED_APPS = [\n    "django.contrib.admin",\n    "django.contrib.gis",\n]\n'
ENGINE = 'DATABASES = {"default": {"ENGINE": "django.contrib.gis.db.backends.postgis"}}\n'
PLAIN = 'INSTALLED_APPS = ["django.contrib.admin"]\nDATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3"}}\n'


def test_signal_from_installed_apps_and_engine_but_not_comments(tmp_path):
    assert gd.uses_geodjango(_repo(tmp_path / "a", GIS)) is True
    assert gd.uses_geodjango(_repo(tmp_path / "b", ENGINE)) is True
    assert gd.uses_geodjango(_repo(tmp_path / "c", PLAIN)) is False
    assert gd.uses_geodjango(_repo(tmp_path / "d", '# "django.contrib.gis"\n' + PLAIN)) is False


def test_host_gdal_detection_is_deterministic(monkeypatch, tmp_path):
    monkeypatch.delenv("GDAL_LIBRARY_PATH", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(gd.ctypes.util, "find_library", lambda n: None)
    assert gd.host_has_gdal() is False
    lib = tmp_path / "gdal310.dll"
    lib.write_bytes(b"")
    assert gd.host_has_gdal() is True
    lib.unlink()
    monkeypatch.setenv("GDAL_LIBRARY_PATH", str(lib))
    assert gd.host_has_gdal() is False
    lib.write_bytes(b"")
    assert gd.host_has_gdal() is True


@pytest.mark.parametrize("gis, gdal, skip", [(GIS, False, True), (GIS, True, False), (PLAIN, False, False), (PLAIN, True, False)])
def test_skip_only_when_gis_and_no_host_gdal(tmp_path, monkeypatch, gis, gdal, skip):
    monkeypatch.setattr(gd, "host_has_gdal", lambda: gdal)
    assert gd.skip_host_attempt(_repo(tmp_path, gis)) is skip


def _run(tmp_path, monkeypatch, settings, gdal):
    """Boru hattini tek servisli Django icin calistirir; ana makine pip cagrilarini ve konteyner denemelerini sayar."""
    monkeypatch.setattr(gd, "host_has_gdal", lambda: gdal)
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    _repo(tmp_path, settings)
    logs, calls, host_pip = [], [], []
    run = {"logs": logs}
    routes.active_runs["t911"] = run

    async def fake_exec(run_id, req):
        calls.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    stack = SimpleNamespace(framework=SVC_FW, install_command="pip install .",
                            run_command="python manage.py runserver 0.0.0.0:8301")
    req = RunRequest(repo_url="https://example.invalid/x/y", port=8301)

    async def go():
        return await routes._try_container_retry("t911", req, tmp_path, tmp_path, stack, logs.append,
                                                 wc.GEO_SIGNATURE if gd.skip_host_attempt(tmp_path) else None)

    return asyncio.run(go()), calls, logs, run, host_pip


def test_revel_pattern_goes_straight_to_container(tmp_path, monkeypatch):
    took, calls, logs, run, host_pip = _run(tmp_path, monkeypatch, GIS, gdal=False)
    assert took is True and len(calls) == 1 and host_pip == []
    assert gd.LOG_LINE in logs and not any("[RETRY]" in x for x in logs)
    assert run[wc.RETRY_KEY] == "geo_library"
    svc = calls[0].services[0]
    assert svc.framework == "django_docker" and svc.install_command is None
    assert "binutils libproj-dev gdal-bin" in svc.run_command
    # komut, gunluk imzasiyla secilen #462 yolunun komutuyla birebir ayni (yayim bicimi dahil degismedi)
    gdal = ['django.core.exceptions.ImproperlyConfigured: Could not find the GDAL library (tried "gdal310")']
    ref = wc.plan_retry({}, gdal, {"framework": SVC_FW, "install_command": "pip install .", "port": 8301, "working_dir": ".",
                                   "run_command": "python manage.py runserver 0.0.0.0:8301"}, tmp_path)[0]
    assert svc.run_command == ref["run_command"]


def test_gdal_present_or_no_gis_makes_no_direct_choice(tmp_path, monkeypatch):
    for settings, gdal in ((GIS, True), (PLAIN, False)):
        took, calls, logs, run, _ = _run(tmp_path / str(gdal), monkeypatch, settings, gdal)
        assert took is False and calls == [] and gd.LOG_LINE not in logs and wc.RETRY_KEY not in run


def test_no_gis_commands_identical_to_log_driven_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    svc = {"framework": "django", "install_command": "pip install .", "run_command": "python manage.py runserver 0.0.0.0:8301",
           "port": 8301, "working_dir": "."}
    gdal = ['django.core.exceptions.ImproperlyConfigured: Could not find the GDAL library (tried "gdal310")']
    assert wc.plan_retry({}, gdal, svc, tmp_path) == wc.plan_retry({}, [], svc, tmp_path, True, wc.GEO_SIGNATURE)
