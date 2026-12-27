"""Fix #159: paketin kendi derlenmemis .js ciktisini calistiran betik, baslatmadan once 'build' ile derlenir."""
import json
import subprocess
import sys
from pathlib import Path

from backend.services import command_risk
from backend.services.detector import StackDetector
from backend.services.node_pm import containerize_node_service, resolve_node_cmd


def _pkg(root: Path, data) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    p = root / "package.json"
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def _run(root: Path, data, port: int = 3000, lock: str = "") -> str:
    if lock:
        (root / lock).parent.mkdir(parents=True, exist_ok=True)
        (root / lock).write_text("", encoding="utf-8")
    return StackDetector()._inspect_package_json(_pkg(root, data), port)["run_command"]


START = {"build": "tsc", "start": "node dist/index.js"}


def test_missing_output_builds_first(tmp_path):
    assert _run(tmp_path, {"scripts": START}) == "PORT=3000 npm run build && npm start" or \
        _run(tmp_path, {"scripts": START}).endswith("npm run build && npm start")


def test_output_exists_unchanged(tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/index.js").write_text("", encoding="utf-8")
    assert "build" not in _run(tmp_path, {"scripts": START})


def test_no_build_script_unchanged(tmp_path):
    assert "build" not in _run(tmp_path, {"scripts": {"start": "node dist/index.js"}})


def test_prestart_hook_unchanged(tmp_path):
    assert "build" not in _run(tmp_path, {"scripts": {**START, "prestart": "npm run build"}})


def test_self_building_script_unchanged(tmp_path):
    for body in ("tsc && node dist/index.js", "npm run build && node dist/index.js"):
        assert "run build" not in _run(tmp_path, {"scripts": {"build": "tsc", "start": body}})


def test_redirected_script(tmp_path):
    cmd = _run(tmp_path, {"scripts": {"build": "tsc", "start": "npm run serve:prod", "serve:prod": "node dist/main.js"}})
    assert "npm run build && " in cmd


def test_nodemon_dev_script(tmp_path):
    cmd = _run(tmp_path, {"scripts": {"build": "tsc", "dev": "nodemon dist/server.js"}, "dependencies": {"express": "1"}})
    assert "npm run build && " in cmd


def test_subfolder_service(tmp_path):
    _pkg(tmp_path, {"scripts": {"dev": "vite"}, "devDependencies": {"vite": "1"}})
    _pkg(tmp_path / "api", {"scripts": START})
    info = StackDetector()._inspect_package_json(tmp_path / "api" / "package.json", 4000)
    assert "run build && " in info["run_command"]
    (tmp_path / "api/dist").mkdir()
    (tmp_path / "api/dist/index.js").write_text("", encoding="utf-8")
    info = StackDetector()._inspect_package_json(tmp_path / "api" / "package.json", 4000)
    assert "build" not in info["run_command"]


def test_package_managers(tmp_path):
    assert "pnpm run build && " in _run(tmp_path / "a", {"scripts": START}, lock="pnpm-lock.yaml")
    assert "yarn run build && " in _run(tmp_path / "b", {"scripts": START}, lock="yarn.lock")
    assert "npm run build && " in _run(tmp_path / "c", {"scripts": START}, lock="package-lock.json")


def test_unsafe_paths_unchanged(tmp_path):
    for entry in ("../x/index.js", "/abs/index.js", "dist/$(id).js", "dist/a b;c.js"):
        assert "build" not in _run(tmp_path, {"scripts": {"build": "tsc", "start": f"node {entry}"}}), entry


def test_broken_package_json(tmp_path):
    info = StackDetector()._inspect_package_json(_pkg(tmp_path, "{nope"), 3000)
    assert "build" not in (info.get("run_command") or "")


def test_no_guessed_build_name(tmp_path):
    assert "build" not in _run(tmp_path, {"scripts": {"compile": "tsc", "start": "node dist/index.js"}})


def test_node_docker_keeps_build(tmp_path):
    _pkg(tmp_path, {"scripts": {"build": "webpack", "start": "NODE_ENV=production node ./dist/server.generated.js"}})
    run = _run(tmp_path, json.loads((tmp_path / "package.json").read_text()))
    svc = {"port": 3000, "working_dir": ".", "run_command": run, "install_command": "npm install", "framework": "node"}
    cmd = containerize_node_service(svc, tmp_path, 12)["run_command"]
    assert "npm run build && npm start" in cmd and cmd.index("npm install") < cmd.index("npm run build")


def test_chain_argv_runs_in_order_and_stops(tmp_path):
    argv = resolve_node_cmd(["x", "&&", "y"])
    assert argv[0] == sys.executable and argv[1] == "-c"
    ok = [sys.executable, "-c", argv[2], json.dumps([[sys.executable, "-c", "print('a')"], [sys.executable, "-c", "print('b')"]])]
    out = subprocess.run(ok, capture_output=True, text=True).stdout
    assert out.index("a\n") < out.index("b\n")
    bad = [sys.executable, "-c", argv[2], json.dumps([[sys.executable, "-c", "raise SystemExit(3)"], [sys.executable, "-c", "print('NO')"]])]
    r = subprocess.run(bad, capture_output=True, text=True)
    assert r.returncode == 3 and "NO" not in r.stdout and "adim basarisiz" in r.stdout


def test_command_risk_not_flagged():
    assert command_risk.assess(["PORT=3000 npm run build && npm start"]) == []


def test_unchanged_commands_identical(tmp_path):
    assert _run(tmp_path, {"scripts": {"start": "node server.js"}}) in ("npm start", "PORT=3000 npm start")
