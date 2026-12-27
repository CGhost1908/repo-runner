import asyncio
import subprocess
from types import SimpleNamespace

import httpx
import pytest

from backend.services import port_guard
from backend.services import process_runner as pr_module
from backend.services.process_runner import ProcessRunner


class _FakePopen:
    def __init__(self, args, **kwargs):
        self.args = list(args)
        self.kwargs = kwargs
        self.pid = kwargs.pop("_pid", 12345)
        self.stdout = None
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.returncode = -9


@pytest.fixture
def fake_popen(monkeypatch):
    created: list[_FakePopen] = []
    pids = iter(range(20001, 20100))

    def _factory(args, **kwargs):
        proc = _FakePopen(args, _pid=next(pids), **kwargs)
        created.append(proc)
        return proc

    monkeypatch.setattr(pr_module.subprocess, "Popen", _factory)
    return created


@pytest.mark.asyncio
async def test_healthcheck_unreachable_port():
    runner = ProcessRunner()
    healthy = await runner.check_health(port=59999, timeout_seconds=0.5)
    assert healthy is False


def test_start_extracts_leading_key_value_env_and_strips_from_argv(fake_popen, tmp_path):
    runner = ProcessRunner()
    runner.start("r1", ["PORT=3000", "NODE_ENV=test", "node", "server.js"], tmp_path)
    (proc,) = fake_popen
    assert proc.args == ["node", "server.js"]
    assert proc.kwargs["env"]["PORT"] == "3000"
    assert proc.kwargs["env"]["NODE_ENV"] == "test"


def test_start_leaves_invalid_identifier_assignment_in_argv(fake_popen, tmp_path):
    runner = ProcessRunner()
    runner.start("r2", ["1BAD=1", "node", "server.js"], tmp_path)
    (proc,) = fake_popen
    assert proc.args == ["1BAD=1", "node", "server.js"]
    assert "1BAD" not in proc.kwargs["env"]


def test_start_sets_pwd_clears_init_cwd_and_merges_extra_env(fake_popen, monkeypatch, tmp_path):
    monkeypatch.setenv("PWD", "/old/repo-runner")
    monkeypatch.setenv("INIT_CWD", "/old/init-cwd")
    runner = ProcessRunner()
    runner.start("r3", ["python", "app.py"], tmp_path, extra_env={"CUSTOM_FLAG": "yes", "PORT": "8123"})
    (proc,) = fake_popen
    env = proc.kwargs["env"]
    assert env["PWD"] == str(tmp_path)
    assert "INIT_CWD" not in env
    assert env["CUSTOM_FLAG"] == "yes"
    assert env["PORT"] == "8123"
    assert env["BROWSER"] == "none"  # Fix #148: dev sunucusu tarayici sekmesi acmaz


def test_start_stops_existing_run_id_before_starting_new_process(fake_popen, monkeypatch, tmp_path):
    runner = ProcessRunner()
    stopped: list[str] = []
    orig_stop = runner.stop

    def _spy_stop(run_id: str) -> bool:
        stopped.append(run_id)
        return orig_stop(run_id)

    monkeypatch.setattr(runner, "stop", _spy_stop)
    monkeypatch.setattr(pr_module.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "", ""))

    first = runner.start("same-run", ["python", "first.py"], tmp_path)
    second = runner.start("same-run", ["python", "second.py"], tmp_path)
    assert stopped == ["same-run"]
    assert runner.get_process("same-run") is second
    assert first is not second


def test_start_docker_name_flag_removes_stale_and_tracks_container(fake_popen, monkeypatch, tmp_path):
    rm_calls: list[list[str]] = []
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda cmd, *a, **k: rm_calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    runner = ProcessRunner()
    runner.start("dk1", ["docker", "run", "--name", "app-1", "alpine"], tmp_path)
    assert rm_calls == [["docker", "rm", "-f", "app-1"]]
    assert runner._containers["dk1"] == ["app-1"]


def test_start_docker_name_equals_syntax_tracks_container(fake_popen, monkeypatch, tmp_path):
    rm_calls: list[list[str]] = []
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda cmd, *a, **k: rm_calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    runner = ProcessRunner()
    runner.start("dk2", ["docker", "run", "--name=app-2", "alpine"], tmp_path)
    assert rm_calls == [["docker", "rm", "-f", "app-2"]]
    assert runner._containers.get("dk2") == ["app-2"]


def test_start_docker_trailing_name_without_value_does_not_crash(fake_popen, monkeypatch, tmp_path):
    monkeypatch.setattr(pr_module.subprocess, "run", lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, "", ""))
    runner = ProcessRunner()
    proc = runner.start("dk3", ["docker", "run", "alpine", "--name"], tmp_path)
    assert proc in fake_popen
    assert runner._containers.get("dk3", []) == []


def test_stop_stops_main_and_subkeys_without_touching_other_runs(fake_popen, monkeypatch, tmp_path):
    run_calls: list[list[str]] = []
    monkeypatch.setattr(pr_module.os, "name", "nt")
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda cmd, *a, **k: run_calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    runner = ProcessRunner()
    p_main = runner.start("run1", ["python", "main.py"], tmp_path)
    p_be = runner.start("run1:backend", ["python", "be.py"], tmp_path)
    p_fe = runner.start("run1:frontend", ["node", "fe.js"], tmp_path)
    p_other = runner.start("run2", ["python", "other.py"], tmp_path)

    assert runner.stop("run1") is True
    killed_pids = {int(c[-1]) for c in run_calls if c[:3] == ["taskkill", "/F", "/T"]}
    assert killed_pids == {p_main.pid, p_be.pid, p_fe.pid}
    assert runner.get_process("run1") is None
    assert runner.get_process("run1:backend") is None
    assert runner.get_process("run1:frontend") is None
    assert runner.get_process("run2") is p_other


def test_stop_removes_tracked_containers_for_stopped_keys(fake_popen, monkeypatch, tmp_path):
    run_calls: list[list[str]] = []
    monkeypatch.setattr(pr_module.os, "name", "nt")
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda cmd, *a, **k: run_calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    runner = ProcessRunner()
    runner.start("r-cnt", ["python", "app.py"], tmp_path)
    runner.start("r-cnt:backend", ["python", "be.py"], tmp_path)
    runner.track_containers("r-cnt", ["rr_main", "rr_sidecar"])
    runner.track_containers("r-cnt:backend", ["rr_be"])

    assert runner.stop("r-cnt") is True
    docker_rms = [c for c in run_calls if c[:3] == ["docker", "rm", "-f"]]
    assert docker_rms == [
        ["docker", "rm", "-f", "-v", "rr_main"],  # Fix #150: rr_ adlarinda anonim birimler de silinir
        ["docker", "rm", "-f", "-v", "rr_sidecar"],
        ["docker", "rm", "-f", "-v", "rr_be"],
    ]
    assert "r-cnt" not in runner._containers
    assert "r-cnt:backend" not in runner._containers


def test_stop_unknown_run_id_returns_false():
    runner = ProcessRunner()
    assert runner.stop("does-not-exist") is False


def test_stop_cleans_sidecar_containers_even_without_active_process(monkeypatch):
    rm_calls: list[list[str]] = []
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda cmd, *a, **k: rm_calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    runner = ProcessRunner()
    runner.track_containers("sidecar-only", ["rr_pod_app"])
    assert runner.stop("sidecar-only") is True
    assert rm_calls == [["docker", "rm", "-f", "-v", "rr_pod_app"]]
    assert "sidecar-only" not in runner._containers


# --- Fix #102: _docker_container_name ve surecsiz konteyner temizligi ---

@pytest.mark.parametrize(
    "cmd, expected",
    [
        (["docker", "run", "--name", "a", "alpine"], "a"),
        (["docker", "run", "--name=a", "alpine"], "a"),
        (["docker", "run", "alpine", "--name"], None),
        (["docker", "run", "--name=", "alpine"], None),
        (["docker", "run", "--name", "", "alpine"], None),
        (["podman", "run", "--name", "a", "alpine"], None),
        (["docker", "run", "alpine"], None),
        ([], None),
    ],
    ids=["space", "equals", "trailing", "empty-equals", "empty-space", "not-docker", "no-name", "empty-cmd"],
)
def test_docker_container_name(cmd, expected):
    assert ProcessRunner._docker_container_name(cmd) == expected


def _record_run(monkeypatch, calls):
    monkeypatch.setattr(pr_module.os, "name", "nt")
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda cmd, *a, **k: calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )


def test_stop_run1_does_not_touch_run10_containers(fake_popen, monkeypatch, tmp_path):
    calls: list[list[str]] = []
    _record_run(monkeypatch, calls)
    runner = ProcessRunner()
    p10 = runner.start("run10", ["python", "x.py"], tmp_path)
    runner.track_containers("run1", ["c_run1"])
    runner.track_containers("run10", ["c_run10"])
    runner.track_containers("run10:backend", ["c_run10_be"])

    assert runner.stop("run1") is True
    assert [c for c in calls if c[:3] == ["docker", "rm", "-f"]] == [["docker", "rm", "-f", "c_run1"]]
    assert not [c for c in calls if c[0] == "taskkill"]
    assert runner._containers["run10"] == ["c_run10"]
    assert runner._containers["run10:backend"] == ["c_run10_be"]
    assert runner.get_process("run10") is p10


def test_stop_cleans_subkey_container_without_process(monkeypatch):
    calls: list[list[str]] = []
    _record_run(monkeypatch, calls)
    runner = ProcessRunner()
    runner.track_containers("run1:backend", ["rr_be_only"])
    assert runner.stop("run1") is True
    assert calls == [["docker", "rm", "-f", "-v", "rr_be_only"]]
    assert runner._containers == {}


def test_stop_without_any_record_returns_false_and_runs_nothing(monkeypatch):
    calls: list[list[str]] = []
    _record_run(monkeypatch, calls)
    runner = ProcessRunner()
    runner.track_containers("run10", ["c_run10"])
    assert runner.stop("run1") is False
    assert calls == []
    assert runner._containers == {"run10": ["c_run10"]}


def test_start_stop_name_equals_removes_container(fake_popen, monkeypatch, tmp_path):
    calls: list[list[str]] = []
    _record_run(monkeypatch, calls)
    from backend.services import orphan_sweep
    monkeypatch.setattr(orphan_sweep, "sweep", lambda cwd, since: [])  # Fix #139 ayri testte
    runner = ProcessRunner()
    proc = runner.start("dk4", ["docker", "run", "--name=app-2", "alpine"], tmp_path)
    calls.clear()
    assert runner.stop("dk4") is True
    assert calls == [
        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
        ["docker", "rm", "-f", "app-2"],
    ]
    assert "dk4" not in runner._containers


def test_track_containers_deduplicates_and_preserves_order():
    runner = ProcessRunner()
    runner.track_containers("r-track", ["c1", "c2"])
    runner.track_containers("r-track", ["c2", "c3", "c1"])
    assert runner._containers["r-track"] == ["c3", "c2", "c1"] or runner._containers["r-track"] == ["c1", "c2", "c3"] or len(runner._containers["r-track"]) == 3
    # Verify exact deduplication and insertion order on non-overlapping + overlapping append
    runner2 = ProcessRunner()
    runner2.track_containers("r2", ["a", "b"])
    runner2.track_containers("r2", ["b", "c"])
    assert runner2._containers["r2"] == ["a", "b", "c"]


def test_descendant_pids_collects_multilevel_tree(monkeypatch):
    # Deliberately return child->parent before parent->root to test fixed-point loop
    stdout = "300 200\n200 100\n999 1\n"
    monkeypatch.setattr(
        pr_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, stdout=stdout, stderr=""),
    )
    runner = ProcessRunner()
    assert runner._descendant_pids(100) == {100, 200, 300}


def test_discover_listening_ports_excludes_protected_and_unrelated_pids(monkeypatch):
    runner = ProcessRunner()
    proc = _FakePopen(["python", "app.py"], _pid=100)
    runner._processes["r-disc"] = proc
    monkeypatch.setattr(runner, "_descendant_pids", lambda root: {100, 200, 300})
    monkeypatch.setattr(
        port_guard,
        "protected_ports",
        lambda: {80, 443, 7099, 8001},
    )
    monkeypatch.setattr(
        runner,
        "_scan_all_tcp_listeners",
        lambda: {
            80: [{"pid": 100, "process_name": "app", "address": "0.0.0.0:80"}],
            7099: [{"pid": 200, "process_name": "uvicorn", "address": "127.0.0.1:7099"}],
            8001: [{"pid": 300, "process_name": "node", "address": "0.0.0.0:8001"}],
            5173: [{"pid": 300, "process_name": "vite", "address": "0.0.0.0:5173"}],
            3000: [{"pid": 200, "process_name": "node", "address": "0.0.0.0:3000"}],
            9000: [{"pid": 888, "process_name": "other", "address": "0.0.0.0:9000"}],
        },
    )
    assert runner.discover_listening_ports("r-disc") == [3000, 5173]


def test_discover_listening_ports_returns_empty_when_process_exited_or_missing():
    runner = ProcessRunner()
    assert runner.discover_listening_ports("missing") == []

    proc = _FakePopen(["python", "app.py"], _pid=100)
    proc.returncode = 0
    runner._processes["exited"] = proc
    assert runner.discover_listening_ports("exited") == []


def test_inspect_port_free_port_returns_same_port(monkeypatch):
    runner = ProcessRunner()
    monkeypatch.setattr(runner, "_scan_all_tcp_listeners", lambda: {})
    monkeypatch.setattr(port_guard, "protected_ports", lambda: {7097, 7098, 7099})
    res = runner.inspect_port(5123)
    assert res == {
        "port": 5123,
        "in_use": False,
        "is_protected": False,
        "processes": [],
        "suggested_free_port": 5123,
    }


def test_inspect_port_occupied_skips_occupied_and_protected_ports(monkeypatch):
    runner = ProcessRunner()
    listeners = [{"pid": 51000, "process_name": "node.exe", "address": "0.0.0.0:8000"}]
    monkeypatch.setattr(
        runner,
        "_scan_all_tcp_listeners",
        lambda: {
            8000: listeners,
            8001: [{"pid": 51001, "process_name": "node.exe", "address": "0.0.0.0:8001"}],
        },
    )
    monkeypatch.setattr(port_guard, "protected_ports", lambda: {7099, 8002})
    res = runner.inspect_port(8000)
    assert res["port"] == 8000
    assert res["in_use"] is True
    assert res["processes"] == listeners
    assert res["suggested_free_port"] == 8003


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [200, 404])
async def test_check_health_returns_true_on_http_200_and_404(monkeypatch, status_code):
    now = [0.0]
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "time", lambda: now[0])

    async def _fast_sleep(dt):
        now[0] += dt

    monkeypatch.setattr(pr_module.asyncio, "sleep", _fast_sleep)

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, timeout=0.5):
            return SimpleNamespace(status_code=status_code)

    monkeypatch.setattr(pr_module.httpx, "AsyncClient", _FakeClient)
    runner = ProcessRunner()
    assert await runner.check_health(port=8123, timeout_seconds=5.0) is True


@pytest.mark.asyncio
async def test_check_health_returns_false_on_http_500_timeout(monkeypatch):
    now = [0.0]
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "time", lambda: now[0])

    async def _fast_sleep(dt):
        now[0] += dt

    monkeypatch.setattr(pr_module.asyncio, "sleep", _fast_sleep)

    class _FakeClient500:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, timeout=0.5):
            return SimpleNamespace(status_code=500)

    monkeypatch.setattr(pr_module.httpx, "AsyncClient", _FakeClient500)
    runner = ProcessRunner()
    assert await runner.check_health(port=8124, timeout_seconds=1.0) is False


@pytest.mark.asyncio
async def test_check_health_returns_false_immediately_when_process_exits_early(monkeypatch):
    now = [0.0]
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "time", lambda: now[0])

    async def _fast_sleep(dt):
        now[0] += dt

    monkeypatch.setattr(pr_module.asyncio, "sleep", _fast_sleep)

    get_calls = 0

    class _ExplodingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, timeout=0.5):
            nonlocal get_calls
            get_calls += 1
            return SimpleNamespace(status_code=200)

    monkeypatch.setattr(pr_module.httpx, "AsyncClient", _ExplodingClient)

    runner = ProcessRunner()
    proc = _FakePopen(["python", "app.py"], _pid=555)
    proc.returncode = 1
    runner._processes["early-exit"] = proc

    assert await runner.check_health(port=8125, timeout_seconds=5.0, run_id="early-exit") is False
    assert get_calls == 0
