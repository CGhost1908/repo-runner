"""Fix #791: yarn tasimayan node imaji ve yarida kalan yan servis imaji (safe-global/safe-client-gateway 658a627). Docker calismaz."""
import json
import shutil
import subprocess

import pytest

from backend.services import node_pm, sidecars

SH = shutil.which("sh") or shutil.which("sh", path="C:/Program Files/Git/bin")


def _script(root, major, pm="yarn@4.18.0", wd=".", install="yarn install", run="yarn start"):
    (root / "package.json").write_text(json.dumps({"scripts": {"start": "node ."}, **({"packageManager": pm} if pm else {})}), encoding="utf-8")
    svc = {"port": 8308, "working_dir": wd, "install_command": install, "run_command": run, "framework": "vite"}
    return node_pm.containerize_node_service(svc, root, major)["run_command"].split('sh -c "', 1)[1].rstrip('"')


def _yarn_path(root):
    (root / ".yarnrc.yml").write_text("nodeLinker: node-modules\n\nyarnPath: .yarn/releases/yarn-4.18.0.cjs\n", encoding="utf-8")


def _runs(script, tools):
    """Komutu gercek sh'de sahte araclarla kosar; yarn yalniz `tools` icindeyse ya da corepack acinca vardir."""
    fakes = "".join(f"{t}() {{ echo {t} $*; }}; " for t in tools)
    npm = "npm() { echo npm $*; corepack() { echo corepack $*; yarn() { echo yarn $*; }; }; }; "
    body = script.replace("[ -f node_modules/.rr_linux ]", "false").replace("touch node_modules/.rr_linux", "true")
    out = subprocess.run([SH, "-c", npm + fakes + body], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    return out.stdout.split("\n")[:-1]


@pytest.mark.skipif(SH is None, reason="sh yok")
@pytest.mark.parametrize("pm, tools, expected", [
    ("yarn@4.18.0", (), ["npm i -g corepack", "corepack enable", "yarn install", "yarn start"]),
    (None, (), ["npm i -g corepack", "corepack enable", "yarn install", "yarn start"]),
    (None, ("yarn",), ["yarn install", "yarn start"]),
], ids=["berry", "klasik", "imajda-var"])
def test_yarn_is_prepared_when_the_image_lacks_it(tmp_path, pm, tools, expected):
    _yarn_path(tmp_path)
    # alt kabukta tanimlanan sahte islev disari cikmaz; gercekte dosya kuruldugu icin parantez onemsiz
    script = _script(tmp_path, 26, pm).replace("(npm i -g corepack && corepack enable)", "{ npm i -g corepack && corepack enable; }")
    script = script.replace("(command -v yarn", "{ command -v yarn", 1).replace("corepack enable; }) &&", "corepack enable; }; } &&", 1)
    assert _runs(script, tools) == expected


def test_old_images_keep_their_command(tmp_path):
    _yarn_path(tmp_path)
    assert _script(tmp_path, 24).startswith("[ -f node_modules/.rr_linux ]")
    assert _script(tmp_path, 24, "yarn@1.22.22").startswith("[ -f")


def test_yarn_berry_without_a_committed_release_needs_corepack(tmp_path):
    """yarn v1, packageManager'i yarn@4 olan depoda calismayi reddeder."""
    assert _script(tmp_path, 24).startswith("corepack enable && ")
    assert _script(tmp_path, 14).startswith("[ -f")


def test_package_manager_of_the_repo_root_counts_for_a_subfolder(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text("{}", encoding="utf-8")
    assert _script(tmp_path, 24, wd="web").startswith("corepack enable && ")


def test_other_managers_do_not_get_yarn(tmp_path):
    assert "corepack" not in _script(tmp_path, 26, None, install="npm install", run="npm start")


PULL = ("Unable to find image 'redis/redis-stack:7.2.0-v10' locally\n7.2.0-v10: Pulling from redis/redis-stack\n"
        + "bccd10f490ab: Pulling fs layer\n" * 9)
BROKEN = PULL + "docker: failed to copy: httpReadSeeker: failed open: unexpected EOF\n\nRun 'docker run --help' for more information\n"
SVC = {"name": "redis", "image": "redis/redis-stack:7.2.0-v10", "env": [], "command": [], "ports": [6379, 8001], "files": []}


def _start(monkeypatch, errors):
    calls, logs, waited = [], [], []

    def docker(args, timeout=0):
        calls.append(args[0])
        error = errors.pop(0) if args[0] == "run" and errors else ""
        return subprocess.CompletedProcess(args, 125 if error else 0, "", error)

    monkeypatch.setattr(sidecars, "_docker", docker)
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda _pod, port, _d: waited.append(port) or True)
    monkeypatch.setattr(sidecars.time, "sleep", lambda _s: None)
    sidecars._start_services("rr_pod_x", [(SVC, "rr_pod_x_redis")], logs.append)
    return calls, logs, waited


def test_interrupted_pull_is_tried_once_more(monkeypatch):
    calls, logs, waited = _start(monkeypatch, [BROKEN])
    assert calls == ["run", "rm", "run"] and waited == [6379, 8001]
    assert any("Fix #791" in line for line in logs) and logs[1].endswith("started")


def test_real_error_is_logged_and_missing_container_is_not_waited_for(monkeypatch):
    calls, logs, waited = _start(monkeypatch, [BROKEN, BROKEN])
    assert calls.count("run") == 2 and waited == []
    assert "unexpected EOF" in next(line for line in logs if "FAILED" in line)
    assert not any("No such container" in line or "not reachable" in line for line in logs)


@pytest.mark.parametrize("error", [
    PULL + "docker: Error response from daemon: manifest for redis/redis-stack:7.2.0-v10 not found: manifest unknown",
    PULL + "docker: pull access denied for redis/redis-stack", PULL + "docker: toomanyrequests: You have reached your pull rate limit",
    PULL + "docker: write /var/lib/docker/x: no space left on device", "docker: Error response from daemon: Conflict. The container name is in use",
    "timed out after 600s",
])
def test_lasting_errors_are_not_retried(monkeypatch, error):
    assert _start(monkeypatch, [error])[0].count("run") == 1
