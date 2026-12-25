"""Fix #104: node_pm.containerize_node_service (old Node era container path).

pnpm preparation in node:<major> images, working-dir normalisation, `{pm} dev` --host.
tmp_path only; no subprocess, Docker or network.
"""
import re

import pytest

from backend.services import node_pm


def _svc(install, run, wd=".", framework="vite", port=5173):
    return {"id": "web", "framework": framework, "working_dir": wd, "port": port,
            "install_command": install, "run_command": run}


def _script(cmd: str) -> str:
    m = re.search(r'sh -c "(.*)"$', cmd)
    assert m, cmd
    return m.group(1)


# --- (ii) pnpm hazirligi --------------------------------------------------------------------------

def test_pnpm_major18_uses_corepack(tmp_path):
    out = node_pm.containerize_node_service(_svc("pnpm install", "pnpm run dev"), tmp_path, 18)
    script = _script(out["run_command"])
    assert script.startswith("corepack enable && ")
    assert "pnpm install" in script
    # hazirlik .rr_linux isaretinden once, her baslatmada
    assert script.index("corepack enable") < script.index(".rr_linux")


@pytest.mark.parametrize("major,pin", [(8, "pnpm@5"), (10, "pnpm@5"), (12, "pnpm@6"), (13, "pnpm@6"),
                                       (14, "pnpm@7"), (15, "pnpm@7")])
def test_pnpm_old_major_installs_matching_pnpm(tmp_path, major, pin):
    out = node_pm.containerize_node_service(_svc("pnpm install", "pnpm run dev"), tmp_path, major)
    script = _script(out["run_command"])
    assert script.startswith(f"npm i -g {pin} && [ -f node_modules/.rr_linux ]")
    assert "corepack" not in script


def test_pnpm_major12_exact_prefix(tmp_path):
    out = node_pm.containerize_node_service(_svc("pnpm install", "pnpm start"), tmp_path, 12)
    assert "npm i -g pnpm@6 && " in out["run_command"]


def test_pnpm_prep_when_only_run_uses_pnpm(tmp_path):
    out = node_pm.containerize_node_service(_svc("npm install", "pnpm start"), tmp_path, 20)
    assert _script(out["run_command"]).startswith("corepack enable && ")


def test_yarn_major14_has_no_pnpm_prep(tmp_path):
    out = node_pm.containerize_node_service(_svc("yarn install", "yarn start"), tmp_path, 14)
    script = _script(out["run_command"])
    assert script.startswith("[ -f node_modules/.rr_linux ]")
    assert "corepack" not in script and "pnpm" not in script


def test_npm_script_unchanged_regression(tmp_path):
    (tmp_path / "frontend").mkdir()
    out = node_pm.containerize_node_service(_svc("npm install", "PORT=3000 npm run dev", wd="frontend",
                                                 port=3000), tmp_path, 12)
    expected_script = (f"[ -f node_modules/.rr_linux ] || ({node_pm.npm_peer_retry('npm install')} && "
                       "touch node_modules/.rr_linux) && npm run dev --host 0.0.0.0")
    name = "rr_" + re.sub(r"[^a-z0-9]", "", f"{tmp_path.name}frontend".lower())[:30] + "_3000"
    mount = tmp_path.resolve().as_posix()
    assert out["run_command"] == (
        f'docker run --rm --name {name} -p 3000:3000 -e PORT=3000 -e HOST=0.0.0.0 -v /app/frontend/node_modules '
        f'-v "{mount}:/app" -w /app/frontend node:12 sh -c "{expected_script}"')
    assert out["framework"] == "vite_docker" and out["install_command"] is None


def test_npm_start_unchanged(tmp_path):
    out = node_pm.containerize_node_service(_svc("npm install", "npm start"), tmp_path, 18)
    assert _script(out["run_command"]).endswith("&& npm start")
    assert "--host" not in out["run_command"]


# --- (i) _container_workdir -----------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    (".storybook", ".storybook"),
    ("web.", "web."),
    ("./apps/web/", "apps/web"),
    ("apps\\web", "apps/web"),
    (".\\apps\\web\\", "apps/web"),
    (".", ""),
    ("./", ""),
    ("", ""),
    (None, ""),
    ("../x", ""),
    ("apps/../../x", ""),
    ("..", ""),
])
def test_container_workdir(raw, expected):
    assert node_pm._container_workdir(raw) == expected


def test_storybook_workdir_in_docker_cmd(tmp_path):
    out = node_pm.containerize_node_service(_svc("npm install", "npm start", wd=".storybook"), tmp_path, 16)
    assert " -w /app/.storybook " in out["run_command"]


def test_backslash_workdir_in_docker_cmd(tmp_path):
    out = node_pm.containerize_node_service(_svc("npm install", "npm start", wd="apps\\web"), tmp_path, 16)
    assert " -w /app/apps/web " in out["run_command"]


def test_dotdot_workdir_falls_back_to_app_root(tmp_path):
    out = node_pm.containerize_node_service(_svc("npm install", "npm start", wd="../evil"), tmp_path, 16)
    assert " -w /app/ " in out["run_command"]
    assert "evil" not in out["run_command"]


# --- (iii) {pm} dev --host --------------------------------------------------------------------------

@pytest.mark.parametrize("install,run", [("yarn install", "yarn dev"), ("pnpm install", "pnpm dev"),
                                         ("pnpm install", "pnpm run dev"), ("npm install", "npm run dev")])
def test_pm_dev_gets_host(tmp_path, install, run):
    out = node_pm.containerize_node_service(_svc(install, run), tmp_path, 18)
    assert _script(out["run_command"]).endswith(f"{run} --host 0.0.0.0")


def test_existing_host_not_duplicated(tmp_path):
    out = node_pm.containerize_node_service(_svc("npm install", "npm run dev -- --host 0.0.0.0"), tmp_path, 18)
    assert out["run_command"].count("--host") == 1


def test_nextjs_pnpm_run_dev_uses_dash_H(tmp_path):
    out = node_pm.containerize_node_service(_svc("pnpm install", "pnpm run dev", framework="nextjs",
                                                 port=3000), tmp_path, 18)
    script = _script(out["run_command"])
    assert script.endswith("pnpm run dev -H 0.0.0.0")
    assert "--host" not in script


@pytest.mark.parametrize("run", ["yarn start", "pnpm run serve", "npm run start"])
def test_start_and_serve_untouched(tmp_path, run):
    out = node_pm.containerize_node_service(_svc("yarn install", run), tmp_path, 18)
    assert _script(out["run_command"]).endswith(f"&& {run}")
