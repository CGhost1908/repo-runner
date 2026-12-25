"""Fix #774: kapsayicidaki `npm install` de ERESOLVE'de bir kez `--legacy-peer-deps` ile denenir (yerelde #162 yapiyordu).

damienbod/AngularWebpackVisualStudio (aefe59e.log): `npm ERR! code ERESOLVE` + `See /root/.npm/eresolve-report.txt for a full report.`
-> `[UYARI] Arayüz derlenemedi; yalnız arka uç açık.`; cloudcmd/deepword (875a024) ayni neden.
"""
import os
import shutil
import subprocess

import pytest

from backend.services import command_risk, node_pm, spa_in_project


def _sh():
    git = shutil.which("git")
    found = [os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "sh.exe")] if git and os.name == "nt" else []
    return next((p for p in found if os.path.exists(p)), None) or shutil.which("sh")


@pytest.mark.skipif(not _sh(), reason="sh yok")
@pytest.mark.parametrize("report, code, runs", [(True, 0, 2), (False, 1, 1)])
def test_only_a_peer_conflict_is_retried_once(report, code, runs):
    install = node_pm.npm_peer_retry("npm install")
    script = (f"find() {{ {'echo /root/.npm/eresolve-report.txt' if report else 'true'}; }}; "
              "npm() { echo NPM:$*; case $* in *legacy*) return 0;; esac; return 1; }; " + install)
    done = subprocess.run([_sh(), "-c", script], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
    assert (done.returncode, done.stdout.count("NPM:")) == (code, runs), done


@pytest.mark.parametrize("command", ["pnpm install", "yarn install", "npm install --legacy-peer-deps", "npm install --force", "npm ci && npm run x"])
def test_other_commands_are_unchanged(command):
    assert node_pm.npm_peer_retry(command) == command


def test_node_container_and_spa_build_use_it(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text('{"scripts": {"start": "node a.js", "build": "webpack"}}', encoding="utf-8")
    svc = {"port": 8301, "run_command": "npm start", "install_command": "npm install", "framework": "node"}
    cmd = node_pm.containerize_node_service(svc, tmp_path, 16)["run_command"]
    assert "npm install --legacy-peer-deps" in cmd and "touch node_modules/.rr_linux" in cmd
    assert not command_risk.gate([cmd], False)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(spa_in_project, "find", lambda *_a: tmp_path)
    spa = spa_in_project.plan(tmp_path, "dotnet run", "2019-01-01").commands[0]
    assert "npm install --legacy-peer-deps" in spa and spa.index("legacy") < spa.index("npm run build")
