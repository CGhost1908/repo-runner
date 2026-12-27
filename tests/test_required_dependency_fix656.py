"""Fix #656: kurulan bir paketin zorunlu bagimliligi atlanmaz (Monamoxie/metton-app 3d901e0). Ag, pip ve uv calismaz.

`uv pip check` satirlari uv 0.13.5'in gercek ciktisidir (elle yazilmis dist-info ile, paket kurulmadan alindi)."""
import pytest

from backend.services import pinned_retry
from backend.services.env_manager import EnvManager

REQS = "Django==5.0.6\npydantic==2.7.3\npydantic_core==2.18.4\nmysqlclient==2.0.1\n"
CHECK = ["Checked 2 packages in 897ms", "Found 2 incompatibilities",
         "The package `pydantic` requires `pydantic-core==2.18.4`, but it's not installed",
         "The package `pydantic` requires `typing-extensions>=4.6.1`, but `4.0.0` is installed"]


def _failure(name):
    return ["error: Failed to build `%s==1.0`" % name, "  cause: The build backend returned an error"]


@pytest.fixture
def run_install(tmp_path, monkeypatch):
    """`run_install(paket, denetim)`: paket her basamakta duser; (sonuc, komutlar, gunluk) doner."""
    def go(name, check):
        mgr, cmds, logs = EnvManager(), [], []
        py_bin = tmp_path / "python.exe"
        py_bin.write_text("", encoding="utf-8")
        (tmp_path / "requirements.txt").write_text(REQS, encoding="utf-8")
        monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
        monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
        monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
        monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)
        monkeypatch.setattr(pinned_retry.shutil, "which", lambda _n: "uv")
        override = tmp_path / ".venv" / pinned_retry.OVERRIDE_NAME

        def run(cmd, repo_dir, log_cb, run_id=""):
            cmds.append(cmd)
            if cmd[:3] == ["uv", "pip", "check"]:
                rc, lines = (1 if check else 0), check
            elif "--prefer-binary" in cmd or "uninstall" in cmd:
                rc, lines = 0, []
            else:
                skipped = "--override" in cmd and "python_version < '0'" in override.read_text(encoding="utf-8")
                rc, lines = (0, []) if skipped else (1, _failure(name))
            for line in lines:
                log_cb(line)
            return rc

        monkeypatch.setattr(mgr, "_run_pip_cmd", run)
        return mgr.install_dependencies(tmp_path, "pip install -r requirements.txt", logs.append), cmds, logs
    return go


def test_os_bound_package_does_not_cost_the_other_pins(run_install, monkeypatch):
    monkeypatch.setattr("backend.services.env_manager.is_os_bound_requirement", lambda n: n == "pydantic-core")
    ok, cmds, _logs = run_install("mysqlclient", CHECK)
    assert ok is True and not any("--prefer-binary" in c for c in cmds)


def test_required_dependency_goes_back_to_the_flexible_install(run_install):
    ok, cmds, logs = run_install("pydantic-core", CHECK)
    assert ok is True
    assert cmds[-2][:3] == ["uv", "pip", "uninstall"] and cmds[-2][-1] == "pydantic"
    assert "--prefer-binary" in cmds[-1] and "pydantic" in cmds[-1]
    assert not any("Skipped incompatible package" in line for line in logs)


@pytest.mark.parametrize("check", [[], CHECK], ids=["sorun-yok", "baska-paket-eksik"])
def test_package_nobody_requires_is_still_skipped(run_install, check):
    ok, cmds, logs = run_install("mysqlclient", check)
    assert ok is True and "[WARN] Skipped incompatible package: mysqlclient" in logs
    assert not any("--prefer-binary" in c or "uninstall" in c for c in cmds)
