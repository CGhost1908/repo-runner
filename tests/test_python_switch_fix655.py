"""Fix #655: PyO3'un yazdigi en yuksek Python surumune gecis (Monamoxie/metton-app 3d901e0). Ag, pip ve uv calismaz."""
import pytest

from backend.services import env_manager, pinned_retry, python_switch
from backend.services.env_manager import EnvManager

REQS = "Django==5.0.6\npsycopg2==2.9.9\npydantic==2.7.3\npydantic_core==2.18.4\ntyping_extensions==4.12.2\n"
PSYCOPG = ["ERROR: Failed to build 'psycopg2' when getting requirements to build wheel"]
PYO3 = ["error: Failed to build `pydantic-core==2.18.4`",
        "  cause: The build backend returned an error",
        "         error: the configured Python interpreter version (3.14) is newer than PyO3's maximum supported version (3.12)",
        "         = help: please check if an updated version of PyO3 is available. Current version: 0.21.2"]
COMMAND = "pip install -r requirements.txt"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    """(kurucu, komutlar, kurulan ortam surumleri, betik); betik = her cagrinin (kod, satirlar)i."""
    mgr, cmds, built, script = EnvManager(), [], [], []
    py_bin = tmp_path / ".venv" / "python.exe"
    py_bin.parent.mkdir()
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "create_venv", lambda _d, _log=None, run_id="", version=None: built.append(version))
    monkeypatch.setattr(pinned_retry.shutil, "which", lambda _n: "uv")

    def run(cmd, repo_dir, log_cb, run_id=""):
        cmds.append(cmd)
        rc, lines = script.pop(0)
        for line in lines:
            log_cb(line)
        return rc

    monkeypatch.setattr(mgr, "_run_pip_cmd", run)
    return mgr, cmds, built, script


def _install(tmp_path, mgr, logs=None):
    (tmp_path / "requirements.txt").write_text(REQS, encoding="utf-8")
    return mgr.install_dependencies(tmp_path, COMMAND, (logs if logs is not None else []).append)


def test_pip_failure_switches_python_before_any_pin_is_loosened(tmp_path, manager):
    mgr, cmds, built, script = manager
    logs = []
    script += [(1, PYO3), (0, [])]
    assert _install(tmp_path, mgr, logs) is True
    assert built == ["3.12"] and cmds[0] == cmds[1] and len(cmds) == 2
    assert any("Fix #655" in line for line in logs) and not any("Fix #623" in line for line in logs)


def test_message_seen_only_in_a_pinned_retry_round_restarts_the_original_install(tmp_path, manager):
    """Gercek sira: pip psycopg2'de durdu, PyO3 iletisi ancak uv turunda gorundu."""
    mgr, cmds, built, script = manager
    script += [(1, PSYCOPG), (2, PYO3), (0, [])]
    assert _install(tmp_path, mgr) is True
    assert built == ["3.12"] and "--override" in cmds[1] and cmds[2] == cmds[0]


def test_switch_happens_once_then_the_old_path_continues(tmp_path, manager):
    mgr, cmds, built, script = manager
    older = [PYO3[0], PYO3[2].replace("3.12", "3.11").replace("3.14", "3.12")]
    script += [(1, PYO3), (1, older), (0, [])]
    assert _install(tmp_path, mgr) is True
    assert built == ["3.12"] and "--override" in cmds[2]


def test_failed_environment_build_keeps_the_old_path(tmp_path, manager, monkeypatch):
    mgr, cmds, _built, script = manager
    tries = []

    def broken(_d, _log=None, run_id="", version=None):
        tries.append(version)
        raise RuntimeError("Virtual environment creation was interrupted or failed.")

    monkeypatch.setattr(mgr, "create_venv", broken)
    script += [(1, PYO3), (1, PYO3), (0, [])]
    assert _install(tmp_path, mgr) is True
    assert tries == ["3.12"] and "--override" in cmds[1] and "--override" in cmds[2]


def test_declared_range_blocks_the_switch(tmp_path, manager):
    mgr, cmds, built, script = manager
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nrequires-python = ">=3.13"\n', encoding="utf-8")
    script += [(1, PYO3), (0, [])]
    assert _install(tmp_path, mgr) is True
    assert built == [] and "--override" in cmds[1]


@pytest.mark.parametrize(("output", "version"), [
    ("\n".join(PYO3), "3.12"),
    ("\n".join([PYO3[2], PYO3[2].replace("(3.12)", "(3.11)")]), "3.11"),
    (PYO3[2].replace("(3.12)", "(3.7)"), None),
    ("ERROR: Failed to build 'psycopg2' when getting requirements to build wheel", None),
], ids=["gercek-satir", "en-dusuk", "cok-eski", "ileti-yok"])
def test_supported_version(output, version):
    assert python_switch.supported_version(output, lambda _v: True) == version


def test_linked_venv_is_never_cleared(tmp_path, monkeypatch):
    monkeypatch.setattr(python_switch.shutil, "which", lambda _n: "uv")
    monkeypatch.setattr(python_switch.Path, "is_junction", lambda _p: True)
    switch = python_switch.PythonSwitch(tmp_path, lambda _v: True, lambda _v: pytest.fail("temizlendi"),
                                        lambda: True, lambda _l: None)
    assert switch.retry(PYO3[2]) is None


def test_create_venv_replaces_the_existing_environment_with_the_given_version(tmp_path, monkeypatch):
    seen = []

    class Done:
        returncode = 0

        def __init__(self, cmd, **_kw):
            seen.append(cmd)

        def poll(self):
            return 0

    mgr = EnvManager()
    py_bin = mgr.get_python_bin(tmp_path)
    py_bin.parent.mkdir(parents=True)
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(env_manager.shutil, "which", lambda _n: "uv")
    monkeypatch.setattr(env_manager.subprocess, "Popen", Done)
    assert mgr.create_venv(tmp_path) == py_bin and seen == []
    mgr.create_venv(tmp_path, version="3.12")
    assert seen == [["uv", "venv", "--seed", "--clear", "--python", "3.12", str(tmp_path / ".venv")]]
