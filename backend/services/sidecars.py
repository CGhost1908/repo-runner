"""Infrastructure sidecars (databases, caches, brokers) declared in a repo's docker-compose file.

Kubernetes-style "pod": one placeholder container owns the network namespace and publishes every port;
sidecars (and a containerized app) join it with --network container:<pod>, so the app reaches them on
127.0.0.1 *and* by compose service name (--add-host <name>:127.0.0.1). Natively-run apps reach them
through the ports the pod publishes on the host.
"""
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional

import yaml

COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
INFRA_KEYWORDS = ("mysql", "mariadb", "postgres", "postgis", "redis", "mongo", "rabbitmq", "elasticsearch",
                  "memcached", "minio", "kafka", "zookeeper", "nats", "mailhog", "mailpit", "valkey", "keydb")
READY_TIMEOUT_S = 90
POD_IMAGE = "alpine:3"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())[:24]


def pod_name(repo_dir: Path) -> str:
    return f"rr_pod_{_slug(repo_dir.name)}"


def infra_services(repo_dir: Path) -> list[dict]:
    """Infra services from the first compose file found: name, image, env, command, container ports."""
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).exists()), None)
    if not compose:
        return []
    try:
        data = yaml.safe_load(compose.read_text(encoding="utf-8", errors="ignore")) or {}
    except yaml.YAMLError:
        return []
    out = []
    for name, svc in (data.get("services") or {}).items():
        if not isinstance(svc, dict) or not isinstance(svc.get("image"), str):
            continue
        image_base = svc["image"].split("/")[-1].split(":")[0].lower()
        if not any(k in image_base for k in INFRA_KEYWORDS):
            continue
        env = svc.get("environment") or {}
        if isinstance(env, dict):
            env = [f"{k}={'' if v is None else v}" for k, v in env.items()]
        ports = []
        for p in svc.get("ports") or []:
            m = re.search(r"(?:(\d+):)?(\d+)(?:/\w+)?$", str(p if not isinstance(p, dict) else p.get("published", "")))
            if m:
                ports.append(int(m.group(1) or m.group(2)))
        cmd = svc.get("command")
        out.append({
            "name": str(name),
            "image": svc["image"],
            "env": [str(e) for e in env if "${" not in str(e)],  # unresolved ${VAR} would break docker run
            "command": cmd if isinstance(cmd, list) else (cmd.split() if isinstance(cmd, str) else []),
            "ports": ports,
        })
    return out


def _wait_port(port: int, deadline: float) -> bool:
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(1)
    return False


def start_pod(
    repo_dir: Path, services: list[dict], app_ports: list[tuple[int, int]],
    log: Optional[Callable[[str], None]] = None,
) -> list[str]:
    """Start pod + sidecars; returns container names to remove on stop (sidecars first, pod last)."""
    pod = pod_name(repo_dir)
    names = [f"{pod}_{_slug(s['name'])}" for s in services]
    for n in names + [pod]:
        subprocess.run(["docker", "rm", "-f", n], capture_output=True, check=False)

    publish = []
    for host, cont in app_ports:
        publish += ["-p", f"{host}:{cont}"]
    for port in {p for s in services for p in s["ports"]}:
        if _wait_port(port, time.time() + 1):  # host port taken (e.g. a local MySQL): pod-internal access only
            if log:
                log(f"[SIDECAR] host port :{port} busy; not publishing it")
            continue
        publish += ["-p", f"{port}:{port}"]
    # Members of a container network share the pod's /etc/hosts: docker rejects --add-host on them
    hosts = [a for s in services for a in ("--add-host", f"{s['name']}:127.0.0.1")]
    subprocess.run(["docker", "run", "-d", "--name", pod, *publish, *hosts, POD_IMAGE, "sleep", "infinity"],
                   capture_output=True, check=False)

    for svc, name in zip(services, names):
        env_args = [a for e in svc["env"] for a in ("-e", e)]
        res = subprocess.run(
            ["docker", "run", "-d", "--name", name, "--network", f"container:{pod}", *env_args, svc["image"], *svc["command"]],
            capture_output=True, text=True, check=False,
        )
        if log:
            log(f"[SIDECAR] {svc['name']} ({svc['image']}) " + ("started" if res.returncode == 0 else f"FAILED: {res.stderr.strip()[:200]}"))

    deadline = time.time() + READY_TIMEOUT_S
    for svc in services:
        for port in svc["ports"]:
            ok = _wait_port(port, deadline)
            if log:
                log(f"[SIDECAR] {svc['name']} :{port} {'ready' if ok else 'not reachable (continuing)'}")
    return names + [pod]


def join_pod(cmd: list[str], repo_dir: Path, services: list[dict]) -> list[str]:
    """Rewrite a `docker run` app command to share the pod network (its -p mappings move to the pod)."""
    out, skip = [], False
    for tok in cmd:
        if skip:
            skip = False
            continue
        if tok == "-p":
            skip = True
            continue
        out.append(tok)
    return out[:2] + ["--network", f"container:{pod_name(repo_dir)}"] + out[2:]


def published_ports(cmd: list[str]) -> list[tuple[int, int]]:
    pairs = []
    for i, tok in enumerate(cmd[:-1]):
        if tok == "-p":
            host, _, cont = cmd[i + 1].partition(":")
            if host.isdigit() and cont.isdigit():
                pairs.append((int(host), int(cont)))
    return pairs
