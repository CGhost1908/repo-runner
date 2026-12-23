"""Fix #212: sidecar host ports must not collide between parallel pods (RAWeb vs project-real-estate: 'port is
already allocated' on a fixed :3306/:6379/:1025/:8025). No real docker, process or network: subprocess.run and the
port probes are faked; a tiny fake docker host tracks which loopback ports are taken."""
import subprocess
import threading
from types import SimpleNamespace

import pytest

from backend.services import process_runner as pr_module
from backend.services import sidecars
from backend.services.process_runner import ProcessRunner

COMPOSE = (
    "services:\n"
    "  db:\n    image: mariadb:11\n    ports:\n      - \"3306:3306\"\n"
    "  cache:\n    image: redis:7\n    ports:\n      - \"6379:6379\"\n"
)


class FakeHost:
    """Thread-safe stand-in for the docker daemon: `-p ip:host:cont` fails when `host` is already published."""

    def __init__(self, taken=()):
        self.lock = threading.Lock()
        self.taken = set(taken)
        self.pods: dict[str, list[str]] = {}
        self.calls: list[list[str]] = []
        self.pod_failures: list[str] = []   # queued stderr for the next pod `run`

    def run(self, argv, **kw):
        assert kw.get("timeout"), f"subprocess call without timeout: {argv}"
        with self.lock:
            self.calls.append(argv)
            if argv[1] == "run" and "sleep" in argv:
                if self.pod_failures:
                    return subprocess.CompletedProcess(argv, 125, "", self.pod_failures.pop(0))
                pubs = [argv[i + 1] for i, t in enumerate(argv) if t == "-p"]
                hosts = [int(p.split(":")[1]) for p in pubs]
                busy = [h for h in hosts if h in self.taken]
                if busy:
                    return subprocess.CompletedProcess(
                        argv, 125, "", f"docker: Error response from daemon: Bind for 127.0.0.1:{busy[0]} failed: "
                                       f"port is already allocated.")
                self.taken.update(hosts)
                self.pods[argv[argv.index("--name") + 1]] = pubs
            return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    sidecars._RESERVED_HOST_PORTS.clear()
    sidecars._POD_PORT_MAPS.clear()
    yield
    sidecars._RESERVED_HOST_PORTS.clear()
    sidecars._POD_PORT_MAPS.clear()


@pytest.fixture
def host(monkeypatch):
    h = FakeHost()
    fresh = iter(range(41000, 41100))
    monkeypatch.setattr(sidecars.subprocess, "run", h.run)
    monkeypatch.setattr(sidecars.time, "sleep", lambda s: None)
    # every probe says "free": the worst case where two pods both think :3306 is theirs
    monkeypatch.setattr(sidecars, "_wait_port", lambda port, deadline: False)
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda pod, port, deadline: True)
    monkeypatch.setattr(sidecars, "_free_host_port", lambda exclude: next(p for p in fresh if p not in exclude))
    return h


def _repo(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    (d / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    return d, sidecars.infra_services(d)


def _pubs(host, repo):
    return host.pods[sidecars.pod_name(repo)]


def test_single_pod_behaviour_unchanged(tmp_path, host):
    repo, infra = _repo(tmp_path, "solo")
    logs = []
    names = sidecars.start_pod(repo, infra, [], log=logs.append)
    assert sorted(_pubs(host, repo)) == ["127.0.0.1:3306:3306", "127.0.0.1:6379:6379"]
    assert names[-1] == sidecars.pod_name(repo)
    assert sidecars.port_overrides(names) == {}          # nothing moved: env stays as the repo wrote it
    assert not any("busy" in m or "değişti" in m for m in logs)


def test_two_concurrent_pods_do_not_collide(tmp_path, host):
    (a, infra_a), (b, infra_b) = _repo(tmp_path, "raweb"), _repo(tmp_path, "realestate")
    logs = {"a": [], "b": []}
    out = {}
    start = threading.Barrier(2)

    def go(key, repo, infra):
        start.wait(timeout=5)
        out[key] = sidecars.start_pod(repo, infra, [], log=logs[key].append)

    ts = [threading.Thread(target=go, args=("a", a, infra_a)), threading.Thread(target=go, args=("b", b, infra_b))]
    [t.start() for t in ts]
    [t.join(timeout=10) for t in ts]
    assert set(out) == {"a", "b"}
    pa, pb = _pubs(host, a), _pubs(host, b)
    host_ports = [int(p.split(":")[1]) for p in pa + pb]
    assert len(host_ports) == 4 and len(set(host_ports)) == 4           # no host port published twice
    assert all(p.startswith("127.0.0.1:") for p in pa + pb)             # loopback only
    assert not any("pod başlatılamadı" in m for k in logs for m in logs[k])   # no docker failure at all
    moved = [sidecars.port_overrides(out[k]) for k in ("a", "b")]
    assert sorted(len(m) for m in moved) == [0, 2]                      # exactly one pod had to move
    for k in ("a", "b"):                                                # container side is never changed
        assert all(p.endswith((":3306", ":6379")) for p in _pubs(host, a if k == "a" else b))


def test_docker_port_conflict_is_retried_on_free_ports_and_logged(tmp_path, host):
    repo, infra = _repo(tmp_path, "late")
    host.taken.add(3306)                         # a foreign publisher the probe could not see
    logs = []
    names = sidecars.start_pod(repo, infra, [], log=logs.append)
    pubs = _pubs(host, repo)
    assert all(p.startswith("127.0.0.1:") for p in pubs) and not any(":3306:" in p for p in pubs)
    assert any("port is already allocated" in m for m in logs)          # the docker reason is no longer swallowed
    assert any(c[1] == "rm" and sidecars.pod_name(repo) in c for c in host.calls[1:])
    assert set(sidecars.port_overrides(names)) == {3306, 6379}


def test_non_port_failure_is_not_retried(tmp_path, host):
    repo, infra = _repo(tmp_path, "nodocker")
    host.pod_failures.append("docker: image alpine:3 not found")
    logs = []
    sidecars.start_pod(repo, infra, [], log=logs.append)
    assert sum(1 for c in host.calls if c[1] == "run" and "sleep" in c) == 1
    assert any("alpine:3 not found" in m for m in logs)


def test_containerized_app_does_not_publish_sidecar_ports(tmp_path, host):
    repo, infra = _repo(tmp_path, "dockerapp")
    logs = []
    names = sidecars.start_pod(repo, infra, [(8315, 8315)], log=logs.append)
    assert _pubs(host, repo) == ["127.0.0.1:8315:8315"]                 # only the app port, loopback only
    assert sidecars.port_overrides(names) == {}
    assert any("yayımlanmıyor" in m for m in logs)


def test_remap_env_rewrites_only_moved_ports():
    env = {"DB_PORT": "3306", "REDIS_PORT": "6379", "DATABASE_URL": "mysql://u@127.0.0.1:3306/x",
           "MAIL_HOST": "mailpit", "APP_PORT": "8080", "OTHER_URL": "http://example.com:3306/"}
    assert sidecars.remap_env(env, {3306: 41000}) == {
        "DB_PORT": "41000", "DATABASE_URL": "mysql://u@127.0.0.1:41000/x"}
    assert sidecars.remap_env(env, {}) == {}


def test_native_app_env_follows_moved_port_and_pod_release(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("# c\nDB_PORT=3306\nREDIS_PORT='6379'\nAPP_NAME=x\n", encoding="utf-8")
    created = []
    monkeypatch.setattr(pr_module.subprocess, "Popen",
                        lambda args, **kw: created.append(SimpleNamespace(args=args, kwargs=kw, pid=1, stdout=None))
                        or created[-1])
    monkeypatch.setattr(pr_module.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    sidecars._POD_PORT_MAPS["rr_pod_x"] = {3306: 41000}
    sidecars._RESERVED_HOST_PORTS.add(41000)
    runner = ProcessRunner()
    runner.track_containers("run1", ["rr_pod_x_db", "rr_pod_x"])
    runner.start("run1", ["php", "artisan", "serve"], tmp_path)
    env = created[0].kwargs["env"]
    assert env["DB_PORT"] == "41000" and "REDIS_PORT" not in env and "APP_NAME" not in env
    runner._remove_container("rr_pod_x")                 # stop path releases the reservation
    assert "rr_pod_x" not in sidecars._POD_PORT_MAPS and 41000 not in sidecars._RESERVED_HOST_PORTS
