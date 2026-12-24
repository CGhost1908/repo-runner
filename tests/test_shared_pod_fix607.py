"""Fix #607: cok servisli kosuda yan servis adresleri ihtiyaci olan her arka uca verilir; pod bir kez kurulur. Docker yok."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import dotenv_override, process_runner as pr, shared_pod, sidecars

PG = {"name": "postgres", "image": "postgres:16", "env": [], "port_pairs": [(5432, 5432)]}
REDIS = {"name": "redis", "image": "redis:7", "env": [], "port_pairs": [(6379, 6379)]}


class Runner:
    def __init__(self, crash_once=()):
        self.crash_once, self.live, self.started, self.stopped = list(crash_once), {}, [], []
        self.containers, self.shared, self.freed = {}, {}, []

    def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
        assert key not in self.live
        ok = key not in self.crash_once
        if not ok:
            self.crash_once.remove(key)
            log_cb("boom")
        self.live[key] = ok
        self.started.append((key, list(cmd)))
        return SimpleNamespace(poll=lambda: None if ok else 1, returncode=None if ok else 1)

    def stop(self, key, children=True):
        self.live.pop(key, None)
        self.containers.pop(key, None)
        self.stopped.append(key)
        return True

    def track_containers(self, key, names):
        self.containers[key] = names

    def share_pod(self, key, owner):
        self.shared[key] = owner

    def release_previous(self, key):
        return False

    def free_port(self, port, log=None):
        self.freed.append(port)
        return []

    def discover_listening_ports(self, key):
        return []

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        return self.live.get(run_id, False)


def _svc(name, port, role="backend", run="python app.py"):
    return ServiceConfig(id=name, role=role, name=name, framework="flask", working_dir=name, install_command=None,
                         run_command=run, port=port)


def _run(tmp_path, monkeypatch, runner, svcs, infra):
    pods = []
    for s in svcs:
        (tmp_path / s.working_dir).mkdir(exist_ok=True)
    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        framework="flask", is_standard=True, ai_requirements=None, install_command=None, run_command=None,
        entrypoint=None, services=[], detected_files=[]))
    monkeypatch.setattr(sidecars, "infra_services", lambda d: [dict(s) for s in infra.get(
        "." if Path(d).resolve() == tmp_path.resolve() else Path(d).name, [])])

    def start_pod(repo, services, app_ports, log=None, **kw):
        pods.append(([s["name"] for s in services], app_ports, kw))
        return ["rr_pod_x"]

    monkeypatch.setattr(sidecars, "start_pod", start_pod)
    monkeypatch.setattr(sidecars, "pod_host_ports", lambda pod: {})
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"r": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("r", RunRequest(services=svcs, port=svcs[0].port)))
    return runs["r"], pods


def _env(tmp_path, name, text):
    (tmp_path / name).mkdir(exist_ok=True)
    (tmp_path / name / ".env").write_text(text, encoding="utf-8")


def test_second_backend_gets_the_address_from_one_pod(tmp_path, monkeypatch):
    _env(tmp_path, "api", "DB_HOST=postgres\n")
    _env(tmp_path, "worker", "DATABASE_URL=postgresql://u:p@postgres:5432/x\n")
    runner = Runner()
    run, pods = _run(tmp_path, monkeypatch, runner,
                     [_svc("api", 8001), _svc("worker", 8002), _svc("web", 5173, "frontend", "npm run dev")], {".": [PG]})
    cmds = dict(runner.started)
    assert "DB_HOST=127.0.0.1" in cmds["r"]
    assert "DATABASE_URL=postgresql://u:p@127.0.0.1:5432/x" in cmds["r:worker"]
    assert cmds["r:web"] == ["npm", "run", "dev"]                       # on yuze veritabani adresi verilmez
    assert pods == [(["postgres"], [], {})] and runner.shared == {"r:worker": "r"} and run["is_healthy"] is True


def test_pod_starts_for_a_later_backend_when_the_first_service_needs_none(tmp_path, monkeypatch):
    _env(tmp_path, "api", "DB_HOST=postgres\n")
    runner = Runner()
    _, pods = _run(tmp_path, monkeypatch, runner, [_svc("web", 5173, "frontend", "npm run dev"), _svc("api", 8001)],
                   {"api": [PG]})
    assert pods == [(["postgres"], [], {})] and runner.containers == {"r:api": ["rr_pod_x"]}
    assert "DB_HOST=127.0.0.1" in dict(runner.started)["r:api"]


def test_sidecar_declared_only_by_the_second_backend_joins_the_pod(tmp_path, monkeypatch):
    mine = {**REDIS, "app_env": {"REDIS_PASSWORD": "s"}, "native_env": True}
    runner = Runner()
    _, pods = _run(tmp_path, monkeypatch, runner, [_svc("api", 8001), _svc("worker", 8002)],
                   {"api": [PG], "worker": [mine, {**PG, "name": "db"}]})
    cmds = dict(runner.started)
    assert pods == [(["postgres", "redis"], [], {})]                     # ayni port ikinci kez kurulmaz
    assert "REDIS_PASSWORD=s" in cmds["r:worker"] and "REDIS_PASSWORD=s" not in cmds["r"]


def test_containerized_partner_is_published_on_the_pod_and_native_access_stays(tmp_path, monkeypatch):
    docker = "docker run --rm --name w -p 8002:8002 img"
    runner = Runner()
    _, pods = _run(tmp_path, monkeypatch, runner, [_svc("api", 8001), _svc("worker", 8002, run=docker)], {".": [PG]})
    assert pods == [(["postgres"], [(8002, 8002)], {"host_access": True})]
    cmd = dict(runner.started)["r:worker"]
    assert "--network" in cmd and "-p" not in cmd
    assert runner.freed == [8001, 8002]                                  # pod'dan sonra 8002 bir daha bosaltilmaz


def test_owner_restart_renews_the_pod_and_only_its_partners(tmp_path, monkeypatch):
    async def once(rules, run_id, request, target_dir, svc_dir, svc, state, lines, stack_info, log):
        return svc if not state.setdefault("n", 0) and not state.update(n=1) else None

    monkeypatch.setattr(routes, "_service_rule_retry", once)
    _env(tmp_path, "worker", "DB_HOST=postgres\n")
    runner = Runner(crash_once=["r"])
    run, pods = _run(tmp_path, monkeypatch, runner,
                     [_svc("api", 8001), _svc("worker", 8002), _svc("web", 5173, "frontend", "npm run dev")], {".": [PG]})
    assert [k for k, _ in runner.started] == ["r", "r:worker", "r:web", "r", "r:worker"]
    assert len(pods) == 2 and run["is_healthy"] is True


def test_real_runner_remaps_moved_ports_for_the_partner(tmp_path, monkeypatch):
    runner, seen = pr.ProcessRunner(), {}

    class Popen:
        pid, stdout, returncode = 1, [], None

        def __init__(self, cmd, env=None, **kw):
            seen.update(env)

        def poll(self):
            return None

        def wait(self, *a, **k):
            return 0

    monkeypatch.setattr(pr.subprocess, "Popen", Popen)
    monkeypatch.setitem(sidecars._POD_PORT_MAPS, "rr_pod_x", {5432: 55432})
    runner.track_containers("r", ["rr_pod_x"])
    runner.share_pod("r:worker", "r")
    runner.start("r:worker", ["DB_URL=postgresql://u:p@127.0.0.1:5432/x", "python", "app.py"], tmp_path)
    assert seen["DB_URL"].endswith(":55432/x") and runner.has_sidecar("r:worker")
    assert "r:worker" not in runner._containers                          # ortagin durmasi pod'u kaldirmaz


@pytest.mark.parametrize("access,published", [(None, False), (True, True)])
def test_start_pod_publishes_sidecar_ports_for_native_partners(tmp_path, monkeypatch, access, published):
    calls = []
    monkeypatch.setattr(sidecars, "_docker", lambda a, timeout=0: calls.append(a) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(sidecars, "_start_services", lambda *a: None)
    monkeypatch.setattr(sidecars, "_assign_host_ports", lambda w, **k: {h: h for h, _ in w})
    sidecars.start_pod(tmp_path, [PG], [(8001, 8001)], None, host_access=access)
    run = next(c for c in calls if c[0] == "run")
    assert ("127.0.0.1:5432:5432" in run) is published and "127.0.0.1:8001:8001" in run


def test_pin_twice_restores_the_repos_own_line(tmp_path):
    (tmp_path / "a.py").write_text("load_dotenv(override=True)", encoding="utf-8")
    (tmp_path / ".env").write_text("DB_HOST=postgres\n", encoding="utf-8")
    dotenv_override.pin(tmp_path, tmp_path, {"DB_HOST": "127.0.0.1"}, {})
    dotenv_override.pin(tmp_path, tmp_path, {"DB_HOST": "localhost"}, {})
    assert sidecars.read_dotenv(tmp_path / ".env")["DB_HOST"] == "localhost"
    dotenv_override.restore(tmp_path, tmp_path)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "DB_HOST=postgres\n"


def test_partner_without_published_port_cannot_join():
    pod = shared_pod.SharedPod(app_hosts={8002})
    assert pod.can_join([(8002, 80)]) and not pod.can_join([(8003, 80)]) and not pod.can_join([])
