"""Fix #468: NASM'siz Windows'ta aws-lc-sys hazir nesneleri kullanir (django-bolt: `NASM command not found!`)."""
from types import SimpleNamespace

import pytest

from backend.services import env_manager as em
from backend.services import native_tools
from backend.services import process_runner as prm

KEY = "AWS_LC_SYS_PREBUILT_NASM"


@pytest.fixture
def host(monkeypatch):
    def setup(name="nt", nasm=None):
        monkeypatch.setattr(native_tools, "os", SimpleNamespace(name=name))
        monkeypatch.setattr(native_tools, "shutil", SimpleNamespace(which=lambda n: nasm))
    monkeypatch.delenv(KEY, raising=False)
    return setup


LEAN = {"CARGO_PROFILE_DEV_DEBUG": "0", "CARGO_INCREMENTAL": "0"}  # Fix #776


def test_only_windows_without_nasm(host):
    host()
    assert native_tools.build_env({"A": "1"}) == {**LEAN, KEY: "1", "A": "1"}
    assert native_tools.build_env({KEY: "0"}) == {**LEAN, KEY: "0"}
    host(nasm="C:/nasm/nasm.exe")
    assert native_tools.build_env({}) == LEAN
    host(name="posix")
    assert native_tools.build_env({}) == LEAN


def test_install_and_start_both_receive_it(host, monkeypatch, tmp_path):
    host()
    seen = []

    def popen(cmd, **k):
        seen.append(k["env"].get(KEY))
        return SimpleNamespace(pid=1, poll=lambda: 0, stdout=None, wait=lambda: 0, returncode=0)

    monkeypatch.setattr(em.subprocess, "Popen", popen)
    em.EnvManager()._run_pip_cmd(["python", "-m", "pip"], tmp_path)
    prm.ProcessRunner().start("r", ["cargo", "run"], tmp_path)
    assert seen == ["1", "1"]
