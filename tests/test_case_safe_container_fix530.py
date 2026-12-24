"""Fix #530/#531/#532: harf cakismasi, eksik wasm-pack ciktisi (green-ecolution 380951c) ve vite `Network:` portu."""
import shutil
import subprocess

import pytest

from backend.services import case_safe_container, node_pm, wasm_pack_step
from backend.services import container_web_port_retry as cwp
from backend.services import windows_container as wc

LOG = r"""../modules/bins/src/town/index.ts(2,10): error TS2724: '"./Bins"' has no exported member named 'Bins'. Did you mean 'bin'?
../modules/bins/src/town/index.ts(2,22): error TS1261: Already included file name 'C:/Users/Eren/.repo-runner/trial-ws/green-ecolution/frontend/modules/bins/src/town/Bins.ts' differs from file name 'C:/Users/Eren/.repo-runner/trial-ws/green-ecolution/frontend/modules/bins/src/town/bins.ts' only in casing.
../packages/domain-wasm/src/index.ts(6,15): error TS2307: Cannot find module '../pkg/domain_wasm.js' or its corresponding type declarations.
 ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL  @green-ecolution/frontend@0.9.0 build: `node ../handbook/src/cli.mjs && tsc -b && vite build`
Exit status 1
 ELIFECYCLE  Command failed with exit code 1.
 ELIFECYCLE  Command failed with exit code 1.
[ERROR] Application process exited unexpectedly (Exit code: 1).""".splitlines()
JUST = '''backend_dir      := "backend"
frontend_dir     := "frontend"

build-domain-wasm:
    @echo "Building domain WASM bindings..."
    cd {{ backend_dir }} && wasm-pack build crates/domain-wasm --target bundler --out-dir ../../../{{ frontend_dir }}/packages/domain-wasm/pkg --release
'''
SVC = {"framework": "node", "working_dir": "frontend", "port": 8308, "install_command": "pnpm install", "run_command": "pnpm start"}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for d in ("frontend", "backend/crates/domain-wasm"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "justfile").write_text(JUST, encoding="utf-8")
    (tmp_path / "backend/crates/domain-wasm/Cargo.toml").write_text("[package]\nname='domain-wasm'\n", encoding="utf-8")
    (tmp_path / "frontend/package.json").write_text('{"scripts":{"start":"pnpm build && pnpm preview"}}', encoding="utf-8")
    (tmp_path / "frontend/.node-version").write_text("v24.12.0\n", encoding="utf-8")
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda t: t)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    return tmp_path


def test_source_is_cloned_inside_and_the_wasm_recipe_runs(repo):
    run = {}
    out, sig = wc.plan_retry(run, LOG, SVC, repo)
    cmd = out["run_command"]
    assert sig.family == "case_collision" and f'-v "{repo.resolve().as_posix()}:/rr-src:ro" -w / node:24 sh -c "git config' in cmd
    assert ":/app\"" not in cmd and "git clone -q /rr-src /app && cp /rr-src/.env /app/.env && cd /app/frontend && {" in cmd
    assert ("(cd /app/backend && wasm-pack build crates/domain-wasm --target bundler --out-dir "
            "../../../frontend/packages/domain-wasm/pkg --release)") in cmd
    assert cmd.index("wasm-pack build") < cmd.index("pnpm install") < cmd.index("pnpm start") and cmd.endswith('; }"')
    assert wc.plan_retry(run, LOG, SVC, repo) is None


@pytest.mark.skipif(not shutil.which("sh"), reason="sh yok")
def test_generated_script_is_valid_shell(repo):
    script = wc.plan_retry({}, LOG, SVC, repo)[0]["run_command"].split('sh -c "', 1)[1][:-1]
    done = subprocess.run([shutil.which("sh"), "-n", "-c", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_missing_wasm_output_alone_keeps_the_bind_mount(repo):
    out, sig = wc.plan_retry({}, [x for x in LOG if "TS1261" not in x], SVC, repo)
    assert sig.family == "wasm_pkg" and ':/app" -w /app/frontend' in out["run_command"] and "git clone" not in out["run_command"]
    (repo / "frontend/packages/domain-wasm/pkg").mkdir(parents=True)
    assert wasm_pack_step.prelude(repo) == ""
    assert wc.plan_retry({}, [x for x in LOG if "TS1261" not in x], SVC, repo) is None


@pytest.mark.parametrize("line", [
    "\twasm-pack build ../outside --target web",
    "\twasm-pack build crates/domain-wasm; curl evil",
    "\twasm-pack build backend/crates/domain-wasm --out-dir ../../../../x",
])
def test_recipes_outside_the_repo_or_with_other_commands_are_ignored(repo, line):
    (repo / "justfile").unlink()
    (repo / "Makefile").write_text("wasm:\n" + line + "\n", encoding="utf-8")
    assert wasm_pack_step.missing_builds(repo) == []


def test_tracked_paths_that_differ_only_in_case(repo):
    blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "justfile"], capture_output=True, text=True).stdout.strip()
    for name in ("src/Bins.ts", "src/bins.ts"):
        subprocess.run(["git", "-c", "core.ignorecase=false", "-C", str(repo), "update-index", "--add", "--cacheinfo",
                        f"100644,{blob},{name}"], check=True)
    assert case_safe_container.tree_collides(repo)
    assert wc.plan_retry({}, ["some failure"], SVC, repo)[1].family == "case_collision"


def test_submodules_are_not_silently_dropped(repo):
    (repo / ".gitmodules").write_text("[submodule]\n", encoding="utf-8")
    assert wc.plan_retry({}, LOG, SVC, repo) is None


def test_vite_network_line_names_the_container_port():
    lines = ["app preview:   \x1b[32m➜\x1b[39m  Local:   https://localhost:5173/", "  \x1b[32m➜\x1b[39m  \x1b[1mNetwork\x1b[22m: https://172.17.0.3:5173/"]
    assert cwp.web_ports_from_log(lines) == {5173: "https"}
    assert cwp.web_ports_from_log(["proxy to http://10.0.0.5:9000", "https://0.0.0.0:443"]) == {443: "https"}
