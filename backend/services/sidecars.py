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
# Fix #90: admin UIs and metric exporters often embed DB/broker names (mongo-express, redisinsight, kafka-ui,
# postgres-exporter) and would otherwise spin up as sidecars, eating RAM and stalling readiness for 90s.
_TOOL_IMAGE_TOKENS = frozenset({
    "commander", "express", "exporter", "ui", "gui", "admin", "dashboard", "web", "browser", "insight",
})
_TOOL_IMAGE_SUBSTRINGS = ("insight", "exporter", "admin")
READY_TIMEOUT_S = 90
POD_IMAGE = "alpine:3"
DOCKER_SHORT_S = 30    # rm / exec / logs
DOCKER_RUN_S = 600     # `docker run -d` may pull the image first
LOOPBACK = "127.0.0.1"  # pod ports are never published on 0.0.0.0 (Fix #48)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())[:24]


def pod_name(repo_dir: Path) -> str:
    return f"rr_pod_{_slug(repo_dir.name)}"


# Fix #48: official DB images exit on first start when no password is configured. Only fixed strings are added
# (no repo input reaches the value); start_pod binds every published pod port to 127.0.0.1 so trust/empty-password
# auth never reaches the LAN.
_PG_AUTH_KEYS = ("POSTGRES_PASSWORD", "POSTGRES_HOST_AUTH_METHOD")
_MYSQL_AUTH_KEYS = ("MYSQL_ROOT_PASSWORD", "MYSQL_ALLOW_EMPTY_PASSWORD", "MYSQL_RANDOM_ROOT_PASSWORD")
_MARIADB_AUTH_KEYS = ("MARIADB_ROOT_PASSWORD", "MARIADB_ALLOW_EMPTY_ROOT_PASSWORD", "MARIADB_RANDOM_ROOT_PASSWORD")


def _default_auth_env(image_base: str, env: list[str]) -> list[str]:
    """`KEY=VAL` lines to add so a password-less compose DB service starts (local pod only)."""
    keys = {str(e).split("=", 1)[0].strip() for e in env}
    if "mariadb" in image_base:
        if not keys & set(_MARIADB_AUTH_KEYS + _MYSQL_AUTH_KEYS):
            return ["MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=yes"]
    elif "mysql" in image_base:
        if not keys & set(_MYSQL_AUTH_KEYS):
            return ["MYSQL_ALLOW_EMPTY_PASSWORD=yes"]
    elif "postgres" in image_base or "postgis" in image_base:
        if not keys & set(_PG_AUTH_KEYS):
            return ["POSTGRES_HOST_AUTH_METHOD=trust"]
    return []


def _image_base(image: str) -> str:
    return image.split("/")[-1].split(":")[0].lower()


def _is_infra_image(image_base: str) -> bool:
    """Return True if image_base names an infra service and not a management UI or exporter."""
    if not any(k in image_base for k in INFRA_KEYWORDS):
        return False
    tokens = re.split(r"[-_.]", image_base)
    if any(t in _TOOL_IMAGE_TOKENS for t in tokens):
        return False
    if any(sub in image_base for sub in _TOOL_IMAGE_SUBSTRINGS):
        return False
    return True


def _compose_services(repo_dir: Path) -> list[tuple[str, dict, str]]:
    """Return (service_name, service_dict, image_base) from the first compose file, or [] on missing/invalid YAML."""
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).exists()), None)
    if not compose:
        return []
    try:
        data = yaml.safe_load(compose.read_text(encoding="utf-8", errors="ignore")) or {}
    except yaml.YAMLError:
        return []
    services = data.get("services")
    if not isinstance(services, dict):
        return []
    return [
        (str(name), svc, _image_base(svc["image"]))
        for name, svc in services.items()
        if isinstance(svc, dict) and isinstance(svc.get("image"), str)
    ]


def skipped_tool_services(repo_dir: Path) -> list[str]:
    """Compose service names matching INFRA_KEYWORDS that Fix #90 skips as management UIs/exporters."""
    return [
        name
        for name, _svc, image_base in _compose_services(repo_dir)
        if any(k in image_base for k in INFRA_KEYWORDS) and not _is_infra_image(image_base)
    ]


def infra_services(repo_dir: Path) -> list[dict]:
    """Infra services from the first compose file found: name, image, env, command, container ports."""
    out = []
    for name, svc, image_base in _compose_services(repo_dir):
        if not _is_infra_image(image_base):
            continue
        env = svc.get("environment") or {}
        if isinstance(env, dict):
            env = [f"{k}={'' if v is None else v}" for k, v in env.items()]
        port_pairs = [pair for p in svc.get("ports") or [] if (pair := _port_pair(p))]
        cmd = svc.get("command")
        env = [str(e) for e in env if "${" not in str(e)]  # unresolved ${VAR} would break docker run
        auth_defaults = _default_auth_env(image_base, env)  # after the ${ filter: a dropped ${PASS} counts as unset
        out.append({
            "name": name,
            "image": svc["image"],
            "env": env + auth_defaults,
            "auth_defaults": auth_defaults,
            "command": cmd if isinstance(cmd, list) else (cmd.split() if isinstance(cmd, str) else []),
            "ports": [h for h, _ in port_pairs],  # host side (kept for callers that only need host ports)
            "port_pairs": port_pairs,              # (host, container): container side is where the service listens
        })
    return out


def _port_pair(entry) -> Optional[tuple[int, int]]:
    """Compose `ports` entry -> (host, container): "5434:5432", "5432", "127.0.0.1:5434:5432/tcp", {published, target}."""
    if isinstance(entry, dict):
        target, published = str(entry.get("target", "")), str(entry.get("published", ""))
        cont = target if target.isdigit() else published
        host = published if published.isdigit() else cont
        return (int(host), int(cont)) if cont.isdigit() else None
    m = re.search(r"(?:(\d+):)?(\d+)(?:/\w+)?$", str(entry))
    if not m:
        return None
    cont = int(m.group(2))
    return (int(m.group(1) or cont), cont)


def _pairs(svc: dict) -> list[tuple[int, int]]:
    return svc.get("port_pairs") or [(p, p) for p in svc.get("ports", [])]


def _docker(args: list[str], timeout: float = DOCKER_SHORT_S) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["docker", *args], 124, "", f"timed out after {timeout:.0f}s")
    except OSError as exc:  # Fix #63: docker CLI yok (FileNotFoundError) -> çökmeden başarısız sonuç
        return subprocess.CompletedProcess(["docker", *args], 127, "", f"Docker bulunamadı (docker komutu PATH'te yok): {exc}")


def _wait_port(port: int, deadline: float) -> bool:
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(1)
    return False


def _wait_in_pod(pod: str, port: int, deadline: float) -> bool:
    """Probe the container port from inside the pod network namespace. A host-side connect is not proof: the
    Docker Desktop port proxy accepts connections on a published port even when nothing listens behind it, and
    DB servers (postgres, redis, mysql<8 banner aside) send nothing until the client speaks, so a byte read fails."""
    while time.time() < deadline:
        if _docker(["exec", pod, "nc", "-z", "-w", "1", "127.0.0.1", str(port)], timeout=10).returncode == 0:
            return True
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
        _docker(["rm", "-f", n])

    if log:
        for s in services:
            for kv in s.get("auth_defaults") or []:
                log(f"[SIDECAR] {s['name']} parola tanımsız; yalnız yerel pod için {kv} eklendi")
        # (detected_files notes are built at detection time; start_pod runs later and only has the run log.)

    # Fix #48 security: every pod port is published on 127.0.0.1 only, so trust/empty-password sidecars (and the
    # app) are not reachable from the LAN. App ports too: check_health probes http://127.0.0.1 first, /open-browser
    # normalizes 0.0.0.0 to 127.0.0.1, and browsers that resolve `localhost` to ::1 first fall back to 127.0.0.1.
    publish = []
    for host, cont in app_ports:
        publish += ["-p", f"{LOOPBACK}:{host}:{cont}"]
    for host, cont in dict.fromkeys(pr for s in services for pr in _pairs(s)):
        if _wait_port(host, time.time() + 1):  # host port taken (e.g. a local MySQL): pod-internal access only
            if log:
                log(f"[SIDECAR] host port :{host} busy; not publishing it")
            continue
        publish += ["-p", f"{LOOPBACK}:{host}:{cont}"]
    if log and publish:
        log(f"[SIDECAR] pod portları yalnız {LOOPBACK} üzerinde yayımlanıyor (LAN'a kapalı; uygulama portları dahil: "
            f"sağlık kontrolü {LOOPBACK} kullanıyor, tarayıcı localhost'ta ::1'den {LOOPBACK}'e düşer)")
    # Members of a container network share the pod's /etc/hosts: docker rejects --add-host on them
    hosts = [a for s in services for a in ("--add-host", f"{s['name']}:127.0.0.1")]
    _docker(["run", "-d", "--name", pod, *publish, *hosts, POD_IMAGE, "sleep", "infinity"], timeout=DOCKER_RUN_S)

    for svc, name in zip(services, names):
        env_args = [a for e in svc["env"] for a in ("-e", e)]
        res = _docker(["run", "-d", "--name", name, "--network", f"container:{pod}", *env_args, svc["image"], *svc["command"]],
                      timeout=DOCKER_RUN_S)
        if log:
            log(f"[SIDECAR] {svc['name']} ({svc['image']}) " + ("started" if res.returncode == 0 else f"FAILED: {res.stderr.strip()[:200]}"))

    deadline = time.time() + READY_TIMEOUT_S
    for svc, name in zip(services, names):
        for _host, cont in _pairs(svc):
            ok = _wait_in_pod(pod, cont, deadline)
            if log:
                log(f"[SIDECAR] {svc['name']} :{cont} (in pod) {'ready' if ok else 'not reachable (continuing)'}")
            if not ok and log:  # surface why (e.g. postgres refusing to init without POSTGRES_PASSWORD)
                tail = _docker(["logs", "--tail", "5", name])
                log(f"[SIDECAR] {svc['name']} last log: {(tail.stdout + tail.stderr).strip()[-400:]}")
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
            # "host:cont", "ip:host:cont", "[::1]:host:cont", optional "/tcp" (the ip part was dropped before Fix #48)
            m = re.fullmatch(r"(?:.*:)?(\d+):(\d+)(?:/\w+)?", cmd[i + 1])
            if m:
                pairs.append((int(m.group(1)), int(m.group(2))))
    return pairs
