"""Fix #233: konteynerdeki uygulama yalniz kendi loopback'ini (127.0.0.1) dinliyorsa yayimlanan porta ulasilamaz.

Uygulama kendi log satirinda "listening on 127.0.0.1:P" dedi ve bind'i degistiren kesin bir env/bayrak bilinmiyorsa
(Fix #232 yalniz kaynakta clap env gorulen Rust projelerini kapsar), AYNI ag alaninda (`--network container:<app>`)
kucuk bir socat yan konteyneri konteynerin eth0 adresinde yayimlanan konteyner portunu dinler ve 127.0.0.1:P'ye iletir.
Kimlik dogrulamaya dokunulmaz: uygulama kendi yerel modunda kalir; ana makinede port yalniz 127.0.0.1'e yayimlanir
(process_runner `-p H:C` -> `-p 127.0.0.1:H:C`). Port yalniz uygulamanin kendi log satirindan gelir, tahmin edilmez.
"""
import re
import subprocess
import threading
from typing import Callable, Optional

FORWARD_IMAGE = "alpine/socat"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# "Listening on http://127.0.0.1:8308", "Agentum listening on 127.0.0.1:7100", "listening addr=127.0.0.1:8000"
_LOOPBACK_LISTEN_RE = re.compile(
    r"\b(?:listening|listen|serving|running|started|bound|bind|starting(?=\s+(?:on|at)\s+https?://))\b[^\n]{0,60}?"
    r"(?:https?://)?(?:127\.0\.0\.1|localhost|\[::1\]):(\d{2,5})\b",
    re.IGNORECASE,
)
_PUBLISH_RE = re.compile(r"(?:(?P<ip>[\d.]+|\[[0-9a-f:]+\]):)?(?P<host>\d+):(?P<cont>\d+)(?:/(?P<proto>\w+))?", re.IGNORECASE)


def loopback_ports_from_log_line(line: str) -> set[int]:
    """Log satirinda uygulamanin YALNIZ loopback'te dinledigini bildirdigi portlar."""
    text = _ANSI_RE.sub("", line or "")
    return {int(m.group(1)) for m in _LOOPBACK_LISTEN_RE.finditer(text) if 1 <= int(m.group(1)) <= 65535}


def loopback_publish(cmd: list[str]) -> list[str]:
    """`docker run` komutundaki IP'siz `-p H:C` yayimlarini `-p 127.0.0.1:H:C` yapar; baska hicbir token degismez."""
    if len(cmd) < 3 or cmd[0] != "docker" or cmd[1] != "run":
        return list(cmd)
    out = list(cmd)
    for i, tok in enumerate(out[:-1]):
        if tok in ("-p", "--publish"):
            m = _PUBLISH_RE.fullmatch(out[i + 1])
            if m and not m.group("ip"):
                out[i + 1] = f"127.0.0.1:{out[i + 1]}"
    return out


def container_ports(cmd: list[str]) -> list[int]:
    """Komuttaki yayimlanan konteyner portlari (`-p [ip:]H:C[/proto]`)."""
    ports: list[int] = []
    if len(cmd) < 3 or cmd[0] != "docker" or cmd[1] != "run":
        return ports
    for i, tok in enumerate(cmd[:-1]):
        if tok in ("-p", "--publish"):
            m = _PUBLISH_RE.fullmatch(cmd[i + 1])
            if m and (m.group("proto") or "tcp").lower() == "tcp":
                ports.append(int(m.group("cont")))
    return ports


def publish_pairs(cmd: list[str]) -> list[tuple[int, int]]:
    """Komuttaki tcp yayimlari (ana makine portu, konteyner portu); `docker run` degilse bos."""
    pairs: list[tuple[int, int]] = []
    if len(cmd) < 3 or cmd[0] != "docker" or cmd[1] != "run":
        return pairs
    for i, tok in enumerate(cmd[:-1]):
        if tok in ("-p", "--publish"):
            m = _PUBLISH_RE.fullmatch(cmd[i + 1])
            if m and (m.group("proto") or "tcp").lower() == "tcp":
                pairs.append((int(m.group("host")), int(m.group("cont"))))
    return pairs


def forward_command(app: str, listen_port: int, target_port: int, net: Optional[str] = None) -> list[str]:
    """Konteynerin eth0 adresinde <listen_port>'u dinleyip 127.0.0.1:<target_port>'a ileten yan konteyner komutu."""
    script = (
        "IP=$(ip -4 -o addr show scope global | sed -n 's/.* inet \\([0-9.]*\\)\\/.*/\\1/p' | head -n1); "
        '[ -n "$IP" ] || exit 1; '
        f'exec socat TCP-LISTEN:{int(listen_port)},bind=$IP,fork,reuseaddr TCP:127.0.0.1:{int(target_port)}'
    )
    net = net or app  # Fix #932: yan servis pod'una katilan uygulamada ag alani pod'un ag alanidir
    return ["docker", "run", "-d", "--rm", "--name", f"{net}_fwd{int(listen_port)}", "--network", f"container:{net}",
            "--entrypoint", "sh", FORWARD_IMAGE, "-c", script]


class LoopbackForwarder:
    """Bir uygulama konteyneri icin log satirlarini izler; gerekirse (konteyner portu basina en cok bir kez) yonlendirir."""

    def __init__(self, app: str, ports: list[int], on_started: Callable[[str], None],
                 log: Optional[Callable[[str], None]] = None, run: Optional[Callable[[list[str]], bool]] = None,
                 net: Optional[str] = None, remove: Optional[Callable[[str], None]] = None) -> None:
        self.app, self.ports, self.net = app, list(ports), net
        self._remove = remove or self._docker_rm
        self._on_started, self._log = on_started, log
        self._run = run or self._docker_run
        self._done: dict[int, int] = {}  # Fix #932: konteyner portu -> yonlendirmenin hedef (loopback) portu
        self._lock = threading.Lock()
        self._starting = threading.Lock()  # Fix #933: iki port art arda yazilirsa baslatmalar siraya girer

    @staticmethod
    def _docker_run(cmd: list[str]) -> bool:
        try:
            return subprocess.run(cmd, capture_output=True, timeout=300, check=False).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _docker_rm(name: str) -> None:
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    def feed(self, line: str) -> None:
        found = loopback_ports_from_log_line(line)
        if not found:
            return
        with self._lock:
            for cport in self.ports:
                if cport in self._done and (self._done[cport] == cport or cport not in found):
                    continue  # zaten kesin port ya da bu satir kesin port degil
                target = cport if cport in found else (sorted(found)[0] if len(found) == 1 else None)
                if target is None:
                    continue
                upgrade = cport in self._done  # Fix #932: yedek yonlendirme kesin cport -> cport ile degisir
                self._done[cport] = target
                threading.Thread(target=self._start, args=(cport, target, upgrade), daemon=True).start()

    def _start(self, cport: int, target: int, upgrade: bool = False) -> None:
        with self._starting:
            if self._done[cport] == target:  # bu arada kesin port gorulduyse yedek hic baslatilmaz
                self._launch(cport, target, upgrade)

    def _launch(self, cport: int, target: int, upgrade: bool) -> None:
        cmd = forward_command(self.app, cport, target, self.net)
        if upgrade:
            self._remove(cmd[cmd.index("--name") + 1])  # eski socat ayni cport'u dinliyor; once kapat
        if self._run(cmd):
            self._on_started(cmd[cmd.index("--name") + 1])
            if self._log:
                self._log(f"[PORT] Uygulama yalnız konteyner içi 127.0.0.1:{target} adresini dinliyor; :{cport} portu "
                          f"aynı ağda socat ile oraya yönlendirildi (ana makinede yalnız 127.0.0.1'e yayımlanır).")
        elif self._log:
            self._log(f"[PORT] 127.0.0.1:{target} için konteyner içi yönlendirme başlatılamadı (:{cport}).")
