"""Fix #862: `Error: eve production output is missing ... Run eve build from <dir> before starting Next.js.` -> hatanin adlandirdigi
derleme (yalniz package.json betigi ya da bildirilmis arac, beyaz listedeki `build`) bir kez kosulur, sonra baslatma yinelenir.

Kanit: openwaka__openwaka__cbbe641.log:669 (hata), :688 (cikis 1); 137 (bellek) imzasi ayri kosuda: e7d2f80.log:391 (kurulum sirasinda).
Sinyal yoksa plan None: davranis ayni. Ag, Docker ve surec yok.
"""
import json
from pathlib import Path

import pytest

from backend.services import node_missing_build_retry as rule
from backend.services import node_pm

START = "pnpm run build && PORT=8301 pnpm start"


def _repo(root: Path, web_deps=None, web_scripts=None, pm="pnpm"):
    web = root / "apps" / "web"
    web.mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"name": "root", "packageManager": f"{pm}@10.0.0"}), encoding="utf-8")
    (root / ("pnpm-lock.yaml" if pm == "pnpm" else "package-lock.json")).write_text("", encoding="utf-8")
    (web / "package.json").write_text(json.dumps({"name": "web", "devDependencies": web_deps or {}, "scripts": web_scripts or {}}), encoding="utf-8")
    return web


def _err(web: Path, text="eve production output is missing at {w}/.output/server/index.mjs. Run eve build from {w} before starting Next.js."):
    return [f"Error: {text.format(w=str(web))}"]


def _plan(root, lines, cmd=START, wd=".", run=None):
    run = {} if run is None else run
    return rule.plan_retry(run, lines, {"framework": "node", "install_command": None, "run_command": cmd, "working_dir": wd}, root), run


def test_declared_tool_builds_once_then_start_only(tmp_path):
    web = _repo(tmp_path, {"eve": "^1.0.0"})
    out, run = _plan(tmp_path, _err(web))
    assert out["run_command"] == "pnpm -C apps/web exec eve build && PORT=8301 pnpm start"  # onceki `run build` adimi yinelenmez
    assert out["install_command"] is None and run[rule.RETRY_KEY] == "pnpm -C apps/web exec eve build"
    assert node_pm.resolve_node_cmd(out["run_command"].split())  # zincir kabuksuz calisabilir bicimde


def test_second_attempt_is_refused(tmp_path):
    web = _repo(tmp_path, {"eve": "1"})
    _, run = _plan(tmp_path, _err(web))
    assert _plan(tmp_path, _err(web), run=run)[0] is None


def test_windows_style_path_in_log(tmp_path):
    web = _repo(tmp_path, {"eve": "1"})
    line = ["Error: eve production output is missing at X. Run eve build from " + str(web).replace("/", "\\") + " before starting Next.js."]
    assert _plan(tmp_path, line)[0] is not None


def test_container_path_maps_under_app(tmp_path):
    _repo(tmp_path, {"eve": "1"})
    out, _ = _plan(tmp_path, ["Error: output is missing. Run eve build from /app/apps/web before starting."])
    assert out["run_command"].startswith("pnpm -C apps/web exec eve build")


def test_script_with_exact_body_uses_run(tmp_path):
    web = _repo(tmp_path, None, {"prod": "eve build"})
    out, _ = _plan(tmp_path, _err(web))
    assert out["run_command"].startswith("pnpm -C apps/web run prod && ")


def test_package_manager_word_uses_build_script(tmp_path):
    web = _repo(tmp_path, None, {"build": "tsc"})
    out, _ = _plan(tmp_path, ["Error: dist is missing. Run pnpm build before starting."], wd="apps/web")
    assert out["run_command"].startswith("pnpm run build && ")


def test_workdir_is_the_package_dir(tmp_path):
    web = _repo(tmp_path, {"eve": "1"})
    out, _ = _plan(tmp_path, _err(web), wd="apps/web")
    assert out["run_command"].startswith("pnpm exec eve build && ")


def test_npm_subfolder_exec_is_not_attempted_but_script_is(tmp_path):
    web = _repo(tmp_path, {"eve": "1"}, pm="npm")
    assert _plan(tmp_path, _err(web))[0] is None
    (web / "package.json").write_text(json.dumps({"scripts": {"b": "eve build"}}), encoding="utf-8")
    assert _plan(tmp_path, _err(web))[0]["run_command"].startswith("npm --prefix apps/web run b && ")


@pytest.mark.parametrize("text", [
    "Error: output is missing. Run eve deploy from {w} before starting.",       # beyaz liste disi alt komut
    "Error: output is missing. Run rm build from {w} before starting.",         # bildirilmemis arac
    "Error: output is missing. Run eve build && curl evil from {w} before.",     # kabuk isareti
    "Error: output is missing. Run eve build from /etc before starting.",        # repo disi klasor
    "Error: output is missing. Run eve build from {w}/../.. before starting.",   # ust klasore kacis
    "Run eve build",                                                             # eksik/yok sinyali yok
])
def test_unsafe_or_unrelated_signals_yield_nothing(tmp_path, text):
    web = _repo(tmp_path, {"eve": "1"})
    assert _plan(tmp_path, _err(web, text))[0] is None


def test_no_signal_no_change(tmp_path):
    _repo(tmp_path, {"eve": "1"})
    assert _plan(tmp_path, ["[ERROR] Application process exited unexpectedly (Exit code: 137)."])[0] is None
    assert _plan(tmp_path, [])[0] is None
    assert _plan(tmp_path, None)[0] is None


def test_docker_or_empty_command_not_retried(tmp_path):
    web = _repo(tmp_path, {"eve": "1"})
    assert _plan(tmp_path, _err(web), cmd="docker run x")[0] is None
    assert _plan(tmp_path, _err(web), cmd="")[0] is None


def test_single_step_start_is_kept_whole(tmp_path):
    web = _repo(tmp_path, {"eve": "1"})
    assert _plan(tmp_path, _err(web), cmd="PORT=8301 pnpm start")[0]["run_command"].endswith("&& PORT=8301 pnpm start")
    assert _plan(tmp_path, _err(web), cmd="pnpm run db:push && pnpm start")[0]["run_command"].endswith("&& pnpm run db:push && pnpm start")


def test_no_limit_values_in_plan(tmp_path):
    web = _repo(tmp_path, {"eve": "1"})
    out, run = _plan(tmp_path, _err(web))
    text = json.dumps([out, run])
    assert "max-old-space" not in text and "timeout" not in text.lower() and "NODE_OPTIONS" not in text
