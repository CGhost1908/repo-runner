"""Fix #247: Node >= 25 resmi imajlarinda corepack yok; pnpm hazirligi once corepack'i kurar.

(iloveitaly/python-starter-template, #224 sonrasi `node:26`: "sh: 1: corepack: not found / pnpm: not found".)
tmp_path yalniz; surec, Docker ve ag yok.
"""
import re

import pytest

from backend.services import node_pm


def _svc(install, run):
    return {"id": "web", "framework": "vite", "working_dir": ".", "port": 5173,
            "install_command": install, "run_command": run}


def _script(cmd: str) -> str:
    m = re.search(r'sh -c "(.*)"$', cmd)
    assert m, cmd
    return m.group(1)


@pytest.mark.parametrize("major", [25, 26, 30])
def test_node_25_plus_installs_corepack_before_enabling_it(tmp_path, major):
    out = node_pm.containerize_node_service(_svc("pnpm install", "pnpm run dev"), tmp_path, major)
    script = _script(out["run_command"])
    assert script.startswith("npm i -g corepack && corepack enable && ")
    assert script.index("npm i -g corepack") < script.index("corepack enable") < script.index(".rr_linux")
    assert '"' not in script.split(" && ")[0]  # sh -c "..." icine cift tirnak girmez


@pytest.mark.parametrize("major", [16, 18, 20, 22, 24])
def test_node_16_to_24_keeps_plain_corepack_enable(tmp_path, major):
    out = node_pm.containerize_node_service(_svc("pnpm install", "pnpm run dev"), tmp_path, major)
    script = _script(out["run_command"])
    assert script.startswith("corepack enable && ")
    assert "npm i -g corepack" not in script


@pytest.mark.parametrize("major", [8, 12, 15])
def test_old_node_pnpm_pins_are_unchanged(tmp_path, major):
    script = _script(node_pm.containerize_node_service(_svc("pnpm install", "pnpm run dev"), tmp_path, major)["run_command"])
    assert "corepack" not in script and script.startswith("npm i -g pnpm@")


@pytest.mark.parametrize("major", [24, 25, 26])
def test_non_pnpm_projects_get_no_preparation(tmp_path, major):
    script = _script(node_pm.containerize_node_service(_svc("npm install", "npm run dev"), tmp_path, major)["run_command"])
    assert "corepack" not in script and script.startswith("[ -f node_modules/.rr_linux ]")
