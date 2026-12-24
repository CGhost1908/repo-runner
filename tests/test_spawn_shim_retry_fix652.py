"""Fix #652: Windows'ta kabuksuz `spawn('pnpm')` (openwaka/openwaka e7d2f80)."""
import asyncio
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import spawn_shim_retry as ss

LOG = ["$ node scripts/with-root-env.mjs pnpm --filter @waka/web build", "Error: spawn pnpm ENOENT",
       "    at ChildProcess._handle.onexit (node:internal/child_process:287:19)", "  syscall: 'spawn pnpm',",
       "[Fix #159] adim basarisiz (cikis 1): corepack.cmd pnpm run build"]
RUN = "pnpm run build && PORT=8308 pnpm start"
windows = pytest.mark.skipif(os.name != "nt", reason="yalniz Windows")


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setattr(ss.Path, "home", classmethod(lambda cls: tmp_path / "home"))


@windows
def test_same_command_is_repeated_once_with_the_redirect():
    run, svc = {}, {"framework": "node", "run_command": RUN, "install_command": "pnpm install"}
    out = ss.plan_retry(run, LOG, svc)
    assert out["run_command"] == RUN and out["install_command"] is None
    assert run["retry_env"]["NODE_OPTIONS"].endswith('shims/spawn-shim.cjs"')
    assert ss.plan_retry(run, LOG, svc) is None


@windows
def test_other_failures_are_left_to_the_container():
    svc = {"framework": "node", "run_command": RUN}
    assert ss.plan_retry({}, ["Error: spawn make ENOENT"], svc) is None
    assert ss.plan_retry({}, LOG, {**svc, "run_command": "docker run x"}) is None


@windows
@pytest.mark.skipif(not shutil.which("node"), reason="node yok")
def test_real_node_resolves_npm_without_a_shell(tmp_path):
    """Gercek node: ESM adli ice aktarma da yonlenir; kabuk karakterleri arguman olarak kalir, baska komut degismez."""
    script = tmp_path / "a.mjs"
    script.write_text('import { spawnSync, spawn } from "node:child_process";\n'
                      'const r = spawnSync("npm", ["--version"], {encoding: "utf8"}); console.log("npm", r.status, r.stdout.trim());\n'
                      'spawn("yok-boyle-komut", []).on("error", e => console.log(e.code));\n', encoding="utf-8")
    plain = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert "npm null" in plain.stdout or plain.returncode != 0
    env = {**os.environ, "NODE_OPTIONS": f'--require "{ss.write_script(tmp_path / "bos luk").as_posix()}"'}
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60, env=env)
    assert "npm 0 " in done.stdout and "ENOENT" in done.stdout, done.stderr


@windows
def test_pipeline_retries_natively_before_the_container(tmp_path, monkeypatch):
    started = []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append((" ".join(cmd), dict(extra_env or {})))
            for ln in LOG if len(started) == 1 else []:
                log_cb(ln)
            dead = 1 if len(started) == 1 else None
            return SimpleNamespace(poll=lambda: dead, returncode=dead)

        def free_port(self, *a):
            return []

        def discover_listening_ports(self, key):
            return []

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            return len(started) == 2

    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"w": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    (tmp_path / "package.json").write_text('{"name":"w","scripts":{"build":"x","start":"y"}}', encoding="utf-8")
    req = RunRequest(port=8308, services=[ServiceConfig(id="backend", role="backend", name="s", framework="node", working_dir=".",
                                                        run_command=RUN, port=8308)])
    asyncio.run(asyncio.wait_for(routes._execute_pipeline("w", req), 40))
    assert len(started) == 2 and "docker" not in started[1][0], runs["w"]["logs"]
    assert "spawn-shim.cjs" in started[1][1].get("NODE_OPTIONS", "") and runs["w"]["is_healthy"] is True
