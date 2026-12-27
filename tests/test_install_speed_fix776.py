"""Fix #776: yerel pip kurulumu .pyc uretmez, yerel cargo derlemesi hata ayiklama bilgisi yazmaz (kapsayicida #145).

Olcum (son 34 kosu): pip'in "Installing collected packages" evresi 1146 sn, yerel cargo 2019 sn.
"""
import sys

from backend.services import native_tools
from backend.services.env_manager import EnvManager


def _child_env(monkeypatch, tmp_path, name):
    lines = []
    code = f"import os; print('SEEN=' + os.environ.get({name!r}, '-'))"
    assert EnvManager()._run_pip_cmd([sys.executable, "-c", code], tmp_path, lines.append) == 0
    return next(x for x in lines if "SEEN=" in x).split("SEEN=")[1].strip()


def test_pip_does_not_compile_every_installed_file(monkeypatch, tmp_path):
    monkeypatch.delenv("PIP_COMPILE", raising=False)
    assert _child_env(monkeypatch, tmp_path, "PIP_COMPILE") == "0"
    monkeypatch.setenv("PIP_COMPILE", "1")
    assert _child_env(monkeypatch, tmp_path, "PIP_COMPILE") == "1"


def test_local_cargo_builds_are_lean_unless_the_user_decides(monkeypatch, tmp_path):
    env = native_tools.build_env({})
    assert (env["CARGO_PROFILE_DEV_DEBUG"], env["CARGO_INCREMENTAL"]) == ("0", "0")
    assert native_tools.build_env({"CARGO_PROFILE_DEV_DEBUG": "2"})["CARGO_PROFILE_DEV_DEBUG"] == "2"
    monkeypatch.delenv("CARGO_INCREMENTAL", raising=False)
    assert _child_env(monkeypatch, tmp_path, "CARGO_INCREMENTAL") == "0"
