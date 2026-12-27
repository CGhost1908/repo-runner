"""/ports/free ve free_port icin koruma kurallari (Fix #44, guvenlik G1).

Saf yardimcilar: korunan portlar ve PID'ler her cagrida ortam degiskenlerinden/ayarlardan yeniden kurulur.
"""
import os

BASE_PROTECTED_PORTS = {7000, 7001}
TRIAL_SERVER_PORTS = {7097, 7098, 7099}  # tools/restart_server.sh deneme sunuculari
MIN_FREEABLE_PORT = 1024
MAX_PORT = 65535
PARENT_CHAIN_DEPTH = 5
# Kapsayici/WSL portlarini bu surecler dinler; oldurmek tek portu degil butun Docker'i (ya da WSL'i) kapatir.
DOCKER_PROCESS_NAMES = {"com.docker.backend.exe", "docker desktop.exe", "vpnkit.exe", "wslrelay.exe"}


def _parse_port(value) -> int | None:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return port if 0 < port <= MAX_PORT else None


def protected_ports() -> set[int]:
    ports = set(BASE_PROTECTED_PORTS) | TRIAL_SERVER_PORTS
    server_port = _parse_port(os.environ.get("REPO_RUNNER_PORT"))
    if server_port:
        ports.add(server_port)
    try:
        from backend.config import Settings
        s = Settings()
        for p in (s.default_frontend_port, s.default_backend_port):
            if _parse_port(p):
                ports.add(int(p))
    except Exception:
        pass
    for raw in (os.environ.get("REPO_RUNNER_PROTECTED_PORTS") or "").split(","):
        p = _parse_port(raw)
        if p:
            ports.add(p)
    return ports


def is_port_in_range(port: int) -> bool:
    return MIN_FREEABLE_PORT <= port <= MAX_PORT


def is_freeable_port(port: int) -> tuple[bool, str]:
    if port < MIN_FREEABLE_PORT:
        return False, f"Port {port} sistem portu (<{MIN_FREEABLE_PORT}); kapatılamaz."
    if port > MAX_PORT:
        return False, f"Port {port} geçersiz (en fazla {MAX_PORT})."
    if port in protected_ports():
        return False, f"Port {port} Repo Runner tarafından korunuyor; kapatılamaz."
    return True, ""


def _parent_chain(start_pid: int) -> set[int]:
    """start_pid'in ustundeki en fazla PARENT_CHAIN_DEPTH surec; psutil yoksa bos."""
    try:
        import psutil  # type: ignore
    except ImportError:
        return set()
    chain: set[int] = set()
    try:
        proc = psutil.Process(start_pid)
        for _ in range(PARENT_CHAIN_DEPTH):
            proc = proc.parent()
            if proc is None:
                break
            chain.add(int(proc.pid))
    except Exception:
        pass
    return chain


def protected_pids() -> set[int]:
    pids = {0, 1, 2, 3, 4, os.getpid()}
    ppid = getattr(os, "getppid", lambda: 0)()
    if ppid:
        pids.add(ppid)
        pids |= _parent_chain(ppid)
    shell = os.environ.get("REPO_RUNNER_PARENT_PID", "")  # Tauri kabugu (backend/desktop.py)
    if shell.isdigit():
        pids.add(int(shell))
    return pids


def is_docker_process(name: str) -> bool:
    return (name or "").lower() in DOCKER_PROCESS_NAMES


def is_protected_pid(pid: int) -> bool:
    return pid <= 4 or pid in protected_pids()
