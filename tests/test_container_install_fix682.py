"""Fix #682: kapsayicida sessiz suren paket kurulumu surec listesiyle taninir, bekleme uzar (Docker yok)."""
import subprocess
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import StatusEnum
from backend.services import build_progress as bp
from backend.services import container_install as ci
from backend.services.process_runner import ProcessRunner

# OpenLightingProject/open-fixture-library 751ecea: kabuk `npm install && ... && npm start` metnini tasir, npm susar
SHELL = "sh -c [ -f node_modules/.rr_linux ] || (rm -rf node_modules && npm install) && npm run build:nuxt && PORT=8301 npm start"
HEAD = "UID   PID   PPID   C   STIME   TTY   TIME   CMD\n"


def _top(*rows):
    return HEAD + "".join(f"root  {pid}  {ppid}  0  07:36  ?  00:00:01  {cmd}\n" for pid, ppid, cmd in rows)


@pytest.mark.parametrize("rows,expected", [
    ([(10, 1, SHELL), (20, 10, "npm install")], True),
    ([(10, 1, SHELL), (20, 10, "npm install"), (30, 20, "sh -c node-gyp rebuild"), (31, 30, "node /x/node-gyp.js rebuild")], True),
    ([(10, 1, "sh -c yarn install && yarn start"), (20, 10, "node /opt/yarn-v1.22.22/bin/yarn.js install")], True),
    ([(10, 1, "sh -c x"), (20, 10, "node /usr/local/bin/pnpm install --no-frozen-lockfile")], True),
    ([(10, 1, "sh -c x"), (20, 10, "/usr/local/bin/python3.12 /usr/local/bin/pip install -r requirements.txt")], True),
    ([(10, 1, "sh -c x"), (20, 10, "python -m pip install -e .")], True),
    ([(10, 1, "sh -c x"), (20, 10, "ruby /usr/local/bin/bundle install --jobs 4")], True),
    ([(10, 1, "sh -c x"), (20, 10, "php /usr/bin/composer install --no-interaction")], True),
    ([(10, 1, "sh -c x"), (20, 10, "java -cp /m/plexus-classworlds-2.jar org.codehaus.plexus.classworlds.launcher.Launcher -q package -DskipTests")], True),
    ([(10, 1, "sh -c x"), (20, 10, "java -cp /m/plexus-classworlds-2.jar org.codehaus.plexus.classworlds.launcher.Launcher spring-boot:run")], False),
    ([(10, 1, "sh -c x"), (20, 10, "java -classpath /app/gradle/wrapper/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain build -x test")], True),
    ([(10, 1, "sh -c x"), (20, 10, "java -classpath /app/gradle/wrapper/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain :app:bootRun")], False),
    ([(10, 1, SHELL)], False),                                                                  # yalniz kabuk metni
    ([(10, 1, SHELL), (20, 10, "npm start"), (30, 20, "node server.js")], False),
    ([(10, 1, "sh -c x"), (20, 10, "npm install"), (30, 10, "node server.js")], False),       # sunucu baslamis
    ([(10, 1, "node server.js --note npm install")], False),
])
def test_process_list_tells_install_from_server(rows, expected):
    assert ci.installing(_top(*rows)) is expected


def test_unreadable_process_list_is_not_an_install():
    assert not ci.installing("") and not ci.installing("Error response from daemon: No such container: x")
    # ust surec sutunu yoksa kurulumun cocugu ile sunucu ayrilamaz; yalniz arac tek basinaysa kabul edilir
    assert ci.installing("PID   USER   TIME   COMMAND\n10  root  0:00  sh -c x\n20  root  0:01  npm install\n")
    assert not ci.installing("PID   USER   TIME   COMMAND\n20  root  0:01  npm install\n30  root  0:01  node a.js\n")


def _run(monkeypatch, top, healthy_at, name="rr_x_8301"):
    """routes._wait_port'un gercek akisi, sahte saatle."""
    import asyncio
    clock, calls, logs = SimpleNamespace(t=0.0), [], []

    async def check(port, timeout_seconds, run_id):
        clock.t += timeout_seconds
        await asyncio.sleep(0)
        return clock.t >= healthy_at

    def docker(cmd, **kw):
        calls.append((clock.t, cmd, kw["timeout"]))
        return top(clock.t)

    real = bp.wait_healthy
    monkeypatch.setattr(routes.build_progress, "wait_healthy", lambda *a, **k: real(*a, **{**k, "clock": lambda: clock.t}))
    real_progress = bp.BuildProgress
    monkeypatch.setattr(routes.build_progress, "BuildProgress", lambda read, port: real_progress(read, port, lambda: clock.t))
    monkeypatch.setattr(ci.subprocess, "run", docker)
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(check_health=check, _processes={}, container_name=lambda key: name))
    monkeypatch.setattr(routes, "active_runs", {"r": {"status": StatusEnum.RUNNING, "logs": ["npm warn deprecated vue@2.7.16"], "services": [1, 2]}})
    ok = asyncio.run(routes._wait_port(8301, "r", 900.0, logs.append, None))
    return ok, calls, logs, clock.t


def _result(text, code=0):
    return subprocess.CompletedProcess([], code, text, "")


def test_silent_install_extends_the_wait_until_the_app_answers(monkeypatch):
    ok, calls, logs, _ = _run(monkeypatch, lambda t: _result(_top((10, 1, SHELL), (20, 10, "npm install"))), healthy_at=1500)
    assert ok and logs and all(l.startswith(bp.EXTEND_MARKER) for l in logs)      # deneme dongusu bu satiri izler
    assert calls[0][1] == ["docker", "top", "rr_x_8301"] and calls[0][2] <= 15
    assert all(b[0] - a[0] >= 30 for a, b in zip(calls, calls[1:]))


def test_endless_install_stops_at_the_cap(monkeypatch):
    ok, _, _, waited = _run(monkeypatch, lambda t: _result(_top((10, 1, SHELL), (20, 10, "npm install"))), healthy_at=9e9)
    assert not ok and waited <= bp.BUILD_CAP_S


def _boom(t):
    raise subprocess.TimeoutExpired("docker", 10)


@pytest.mark.parametrize("top,name", [
    (lambda t: _result(_top((10, 1, SHELL), (20, 10, "npm start"), (30, 20, "node server.js"))), "rr_x"),
    (lambda t: _result("", 1), "rr_x"), (_boom, "rr_x"),
    (lambda t: _result(_top((20, 10, "npm install"))), None),                                 # kapsayici degil
])
def test_old_limit_holds_without_proof(monkeypatch, top, name):
    ok, _, logs, waited = _run(monkeypatch, top, healthy_at=9e9, name=name)
    assert not ok and logs == [] and waited == 900


def test_runner_remembers_the_app_container(monkeypatch, tmp_path):
    runner = ProcessRunner()
    monkeypatch.setattr(runner, "_remove_container", lambda name: None)
    monkeypatch.setattr("backend.services.process_runner.subprocess.Popen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("dur")))
    with pytest.raises(OSError):
        runner.start("r", ["docker", "run", "--rm", "--name", "rr_x_8301", "node:26"], tmp_path)
    assert runner.container_name("r") == "rr_x_8301" and runner.container_name("yok") is None
