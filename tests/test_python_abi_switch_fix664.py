"""Fix #664: uv'nin yazdigi ABI etiketlerine gore Python surumu (davidefiocco/streamlit-fastapi-model-serving 95366e3). Ag ve uv yok."""
import pytest

from backend.services import env_manager, pinned_retry, python_switch
from backend.services.env_manager import EnvManager

HINT = ("hint: You require CPython 3.14 (`cp314`), but we only found wheels for `torch` (v1.11.0) with the following Python "
        "ABI tags: `cp37m`, `cp38`, `cp39`, `cp310`")
TORCHVISION = HINT.replace("`torch` (v1.11.0)", "`torchvision` (v0.12.0)")
PYO3 = "the configured Python interpreter version (3.14) is newer than PyO3's maximum supported version (3.9)"
PILLOW = ["ERROR: Failed to build 'pillow' when getting requirements to build wheel"]
REQS = "fastapi==0.109.0\nnumpy<2\npillow==9.0.1\ntorch==1.11.0\ntorchvision==0.12.0\n"
COMMAND = "pip install -r requirements.txt uvicorn"


@pytest.mark.parametrize(("output", "version"), [
    (HINT, "3.10"),
    (HINT.replace("Python ABI", "Python\n      ABI"), "3.10"),
    (HINT + "\n" + TORCHVISION.replace(", `cp310`", ""), "3.9"),
    (HINT + "\n" + TORCHVISION.replace("`cp37m`, `cp38`, `cp39`, `cp310`", "`cp311`, `cp312`"), None),
    (HINT + "\n" + PYO3, "3.9"),
    (HINT.replace("`cp37m`, `cp38`, `cp39`, `cp310`", "`cp36m`, `cp37m`"), None),
    (HINT.replace("`cp37m`, `cp38`, `cp39`, `cp310`", "`abi3`, `none`, `cp313t`"), None),
    ("hint: Wheels are available for `torch` (v1.11.0) on the following platforms: `win_amd64`", None),
], ids=["gercek-satir", "kirik-satir", "kesisim", "kesisim-yok", "pyo3-ile", "cok-eski", "surumsuz-etiket", "platform"])
def test_highest_version_every_package_supports(output, version):
    assert python_switch.supported_version(output, lambda _v: True) == version


def test_declared_range_picks_the_highest_fitting_version():
    assert python_switch.supported_version(HINT, lambda v: v in ("3.8", "3.9")) == "3.9"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    """(kurucu, komutlar, kurulan surumler, betik). Tarihli kurulum gercek; yalniz komut calistirma sahte."""
    mgr, cmds, built, script = EnvManager(), [], [], []
    py_bin = tmp_path / ".venv" / "python.exe"
    py_bin.parent.mkdir()
    py_bin.write_text("", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text(REQS, encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "repo_commit_date", lambda _d: "2023-03-27")
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "create_venv", lambda _d, _log=None, run_id="", version=None: built.append(version))
    monkeypatch.setattr(env_manager.shutil, "which", lambda _n: "uv")
    monkeypatch.setattr(pinned_retry.shutil, "which", lambda _n: "uv")

    def run(cmd, repo_dir, log_cb, run_id=""):
        cmds.append(cmd)
        rc, lines = script.pop(0)
        for line in lines:
            log_cb(line)
        return rc

    monkeypatch.setattr(mgr, "_run_pip_cmd", run)
    return mgr, cmds, built, script


def test_hint_in_the_dated_install_switches_before_anything_is_loosened(tmp_path, manager):
    mgr, cmds, built, script = manager
    script += [(1, [HINT]), (0, [])]
    logs = []
    assert mgr.install_dependencies(tmp_path, COMMAND, logs.append) is True
    assert built == ["3.10"] and len(cmds) == 2 and cmds[0] == cmds[1] and "--exclude-newer" in cmds[0]
    assert not any("Fix #623" in line for line in logs) and HINT in logs


def test_hint_seen_in_a_pin_loosening_round_also_switches(tmp_path, manager):
    mgr, cmds, built, script = manager
    script += [(1, ["error: baska"]), (1, PILLOW), (1, [HINT]), (0, [])]
    assert mgr.install_dependencies(tmp_path, COMMAND, lambda _l: None) is True
    assert built == ["3.10"] and "--override" in cmds[2] and cmds[3] == cmds[0]


def test_without_a_common_version_the_old_path_runs(tmp_path, manager):
    mgr, cmds, built, script = manager
    other = TORCHVISION.replace("`cp37m`, `cp38`, `cp39`, `cp310`", "`cp311`")
    script += [(1, [HINT, other]), (0, [])]
    assert mgr.install_dependencies(tmp_path, COMMAND, lambda _l: None) is True
    assert built == [] and "pip" in cmds[1] and "--exclude-newer" not in cmds[1]
