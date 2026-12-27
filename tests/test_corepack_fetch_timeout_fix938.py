"""Fix #938: corepack'in donan pnpm/yarn indirmesi kesilir ve yinelenir (ChurtLabs/FlintTrade 3a9c62f)."""
import shutil
import subprocess

import pytest

from backend.services import node_pm

SH = shutil.which("sh")


@pytest.mark.skipif(not SH, reason="sh yok")
@pytest.mark.parametrize("tool_body,pin,code,calls", [
    ("[ -f first ] && exit 0; touch first; sleep 30", "", 0, 2),   # ilk indirme donar, ikincisi iner
    ("exit 1", "", 0, 2),                                          # indirilemedi: asil kurulum yine denenir
    ("exit 0", "", 0, 1),
    ("exit 1", "10.1.0", 1, 2),                                    # sabit surum etkinlesmediyse kurulum surmez
])
def test_a_stuck_download_is_cut_and_repeated(tmp_path, monkeypatch, tool_body, pin, code, calls):
    monkeypatch.setattr(node_pm, "COREPACK_FETCH_SECONDS", 1)
    name = "corepack" if pin else "pnpm"
    (tmp_path / name).write_text(f"#!/bin/sh\necho x >> calls\n{tool_body}\n", encoding="utf-8", newline="\n")
    (tmp_path / name).chmod(0o755)
    script = f'PATH="$PWD:$PATH"; {node_pm.corepack_fetch("pnpm", pin)}echo KURULUM'
    done = subprocess.run([SH, "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=25)
    assert (done.returncode, "KURULUM" in done.stdout) == (code, code == 0)
    assert (tmp_path / "calls").read_text().count("x") == calls


def test_step_fits_into_a_quoted_container_script():
    assert not {'"', "$"} & set(node_pm.corepack_fetch("pnpm") + node_pm.corepack_fetch("pnpm", "10.1.0"))
