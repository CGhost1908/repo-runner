"""Fix #46 (G4, BatBadBut): Windows .cmd/.bat shim'ine cmd metakarakteri giden argv reddedilir.

Yalnizca monkeypatch sahteleri; gercek surec yok.
"""
import pytest

from backend.services import node_pm
from backend.services import process_runner as pr_module
from backend.services.process_runner import ProcessRunner, UnsafeShimArgsError, unsafe_shim_args


class FakePopen:
    instances: list["FakePopen"] = []

    def __init__(self, args, **kwargs):
        self.args, self.kwargs = list(args), kwargs
        self.pid, self.stdout, self.returncode = 50002, None, None
        FakePopen.instances.append(self)

    def poll(self):
        return self.returncode


@pytest.fixture
def fake_nt(monkeypatch):
    FakePopen.instances.clear()
    monkeypatch.setattr(pr_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(node_pm.os, "name", "nt")  # node_pm.os ile pr_module.os ayni modul
    monkeypatch.setattr(node_pm.shutil, "which", lambda name: "C:/fake/" + name)
    yield FakePopen.instances
    FakePopen.instances.clear()


def test_legit_npm_cmd_allowed(fake_nt, tmp_path):
    ProcessRunner().start("g1", "npm run dev -- --port 8000".split(), tmp_path)
    (p,) = fake_nt
    assert p.args == ["npm.cmd", "run", "dev", "--", "--port", "8000"]


@pytest.mark.parametrize("arg,char", [("8000&calc.exe", "&"), ("a|b", "|"), ("out>x.txt", ">"), ("%PATH%", "%")])
def test_metachar_refused(fake_nt, tmp_path, arg, char):
    with pytest.raises(UnsafeShimArgsError) as exc:
        ProcessRunner().start("g2", ["npm", "run", "dev", "--", "--port", arg], tmp_path)
    assert fake_nt == []
    assert f"({char})" in str(exc.value)


def test_exe_target_not_affected(fake_nt, tmp_path):
    ProcessRunner().start("g3", ["python.exe", "app.py", "a&b"], tmp_path)
    (p,) = fake_nt
    assert p.args[-1] == "a&b"


def test_posix_not_affected(monkeypatch, tmp_path):
    FakePopen.instances.clear()
    monkeypatch.setattr(pr_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(node_pm.os, "name", "posix")
    monkeypatch.setattr(node_pm.shutil, "which", lambda name: "/usr/bin/" + name)
    ProcessRunner().start("g4", ["npm", "run", "dev", "a&b|c"], tmp_path)
    (p,) = FakePopen.instances
    assert p.args == ["npm", "run", "dev", "a&b|c"]
    assert unsafe_shim_args(["npm.cmd", "a&b"], os_name="posix") == []
    FakePopen.instances.clear()


def test_message_turkish_and_names_char(fake_nt, tmp_path):
    with pytest.raises(UnsafeShimArgsError) as exc:
        ProcessRunner().start("g5", ["yarn.CMD", "dev", "x^y"], tmp_path)
    msg = str(exc.value)
    assert msg.startswith("Güvenlik:") and "izin verilmeyen karakter (^)" in msg and "Komut çalıştırılmadı." in msg


def test_helper_pure_cases():
    assert unsafe_shim_args(["npm.cmd", "run", "dev", "--", "--host", "0.0.0.0"], os_name="nt") == []
    assert unsafe_shim_args(["run.BAT", 'a"b', "c!d", "x\ny"], os_name="nt") == ['"', "!", "\n"]
    assert unsafe_shim_args(["node.exe", "a&b"], os_name="nt") == []
    assert unsafe_shim_args([], os_name="nt") == []
