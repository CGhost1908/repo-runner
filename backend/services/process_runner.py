import asyncio
import csv
import io
import logging
import os
import re
import subprocess
import threading
import time
import httpx
from pathlib import Path
from typing import Callable, Optional

from backend.services.node_pm import posix_script_env, resolve_node_cmd, with_corepack_shims
from backend.services import build_volumes, container_memory, dotnet_culture, error_page, loopback_forward, native_loopback, native_tools, port_adoption, port_guard, sidecars, streamlit_health

logger = logging.getLogger(__name__)

# Geriye uyumluluk icin taban kume; guncel kume cagri aninda port_guard.protected_ports() ile kurulur.
PROTECTED_PORTS = set(port_guard.BASE_PROTECTED_PORTS)


CMD_SHIM_METACHARS = ("&", "|", "<", ">", "^", "%", '"', "!", "\n", "\r")


class UnsafeShimArgsError(ValueError):
    """Windows .cmd/.bat shim'ine cmd.exe metakarakteri gidecekti (BatBadBut); surec baslatilmadi."""


class PortBusyError(RuntimeError):
    """Port, Repo Runner'a ait olmayan bir Docker kapsayicisinda; bosaltilamaz."""


def unsafe_shim_args(argv: list, os_name: Optional[str] = None) -> list[str]:
    """nt + argv[0] .cmd/.bat ise argv[1:]'de bulunan cmd metakarakterlerini (sirayla, tekrarsiz) dondurur."""
    if (os_name or os.name) != "nt" or not argv or not str(argv[0]).lower().endswith((".cmd", ".bat")):
        return []
    joined = "".join(str(a) for a in argv[1:])
    return [c for c in CMD_SHIM_METACHARS if c in joined]


def _shim_char_label(c: str) -> str:
    return {"\n": "\\n", "\r": "\\r"}.get(c, c)


# Fix #57: onay karti gormeyen kaynaklarin (AI planlayici) komutlarinda kabuk zinciri/yonlendirme/genisletme.
SHELL_METACHARS = ("&", "|", ";", "<", ">", "^", "%", "$", "`", "\n", "\r")


def shell_metachars(command: Optional[str]) -> list[str]:
    """Komut metnindeki kabuk metakarakterleri (sirayla, tekrarsiz); bos/None icin []."""
    return [c for c in SHELL_METACHARS if c in (command or "")]


def shell_refusal_message(chars: list[str]) -> str:
    return f"Güvenlik: komut kabuk karakteri içeriyor ({' '.join(_shim_char_label(c) for c in chars)})"


# Fix #131: sunucu ayakta ama her istege 500 donuyorsa (eksik sema, ulasilamayan Redis) zaman asimini beklemek
# yerine bu sureden sonra saglik kontrolu biter. 502/503/504 baslangic/vekil durumlari oldugundan sayilmaz.
SERVER_ERROR_GRACE_S = 120.0

# Fix #230: `php artisan serve` (tek is parcacikli) ilk isteklerde 2-90 sn'de yanit verir (statamic ~2-3 sn, reviactyl/panel
# 2-17 sn, project-real-estate 25-90 sn; run log'unda istek basina sure satirlari). Istek basina 0.5 sn zaman asimi her
# istegi iptal edip kuyruga yenisini ekliyordu ve hic yanit alinamiyordu. Baglanti kuruldu ama yanit gelmediyse (ReadTimeout:
# surec ayakta, port acik) istek basina sure bu basamaklarla ve kalan toplam sureyle sinirli olarak uzatilir. Baglanti
# hatalarinda ve yanit veren projelerde sure 0.5 sn kalir; kabul olcutu (2xx-4xx) ve toplam sure degismez.
BASE_REQUEST_TIMEOUT_S = 0.5
# Fix #424: istek basina suresi 30 sn'yi asan tek is parcacikli sunucuda her yeni istek terk edilenlerin arkasina girer;
# son basamaklar kuyrugun bosalmasini bekleyecek kadar uzundur (project-real-estate: istek basina 19-89 sn).
SLOW_REQUEST_TIMEOUT_STEPS = (2.0, 8.0, 30.0, 120.0, 300.0)
PATIENT_CONNECT_S = 3.0  # Fix #683: Windows'ta kapali yerel porta baglanti ~2 sn'de reddedilir
PATIENT_RETRY_S = 5.0
# Fix #837 (OregonDigital/OD2 ce89317): sabirli istek yanit beklerken ayni sayfaya yeni istekler yigiliyordu; gelistirme kipindeki
# Rails es zamanli ilk isteklerde `could not obtain a connection from the pool` ve sinif yukleme hatasi verdi. Sabirli istek en cok
# bu kadar yalniz birakilir; sonra oteki denetimler surer (ilk istegi hic bitmeyen uygulama kacirilmaz).
PATIENT_ALONE_S = 300.0

# Fix #172: yalniz https sunan gelistirme sunuculari (vite `server.https`, `Local: https://localhost:8301/`) http
# sagligina yanit vermez; uygulamanin KENDI log satirinda bildirdigi yerel https adresi bu kume ile saglik
# kontrolune iletilir. Port yalniz bu kesin log satirindan gelir, tahmin edilmez.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_LOCAL_HOSTS = frozenset(("127.0.0.1", "localhost", "::1", "[::1]", "0.0.0.0", "[::]"))
_HTTPS_LOG_RE = re.compile(r"https://(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0|\[::\]):(\d{2,5})\b", re.IGNORECASE)


# Fix #834 (davefx/clipboardwire aea9372): `listening addr=0.0.0.0:8484` + `generated self-signed TLS cert for the hub`; adres
# `https://` ile yazilmadigindan yalniz http soruluyor, TLS sunucusu yanit vermiyordu. Olcut gevsemez: https yalniz EK olarak sorulur.
_TLS_CERT_RE = re.compile(r"\b(?:generat|creat|load|us)(?:ed|ing)\b.{0,40}\b(?:self[- ]signed|tls|ssl)\b.{0,20}\bcert", re.IGNORECASE)


def serves_own_certificate(line: str) -> bool:
    """Sunucu kendi TLS sertifikasini urettigini/yukledigini bildiriyor mu?"""
    return bool(_TLS_CERT_RE.search(_ANSI_RE.sub("", line or "")))


def https_ports_from_log_line(line: str) -> set[int]:
    """Log satirindaki yerel `https://host:PORT` adreslerinin portlari (uzak ana makineler yok sayilir)."""
    text = _ANSI_RE.sub("", line or "")
    # vite `https://localhost:[1m8301[22m/` gibi renk kodlari porta girebilir: kodlar silindikten sonra eslenir
    return {int(m.group(2)) for m in _HTTPS_LOG_RE.finditer(text) if 1 <= int(m.group(2)) <= 65535}


def tls_verify_for_host(host: str) -> bool:
    """https saglik kontrolunde sertifika dogrulamasi yapilsin mi?

    GUVENLIK: dogrulama YALNIZ yerel adreslerde (127.0.0.1, ::1, localhost, 0.0.0.0) atlanir; gelistirme
    sunuculari kendinden imzali sertifika (vite basicSsl/mkcert) kullanir ve bu uclar kendi makinemizdir.
    Uzak bir ana makine icin her zaman True doner: dogrulama asla atlanmaz.
    """
    return (host or "").strip().lower() not in _LOCAL_HOSTS


class ProcessRunner:
    def __init__(self):
        self._processes: dict[str, subprocess.Popen] = {}
        self._pid_details_cache: dict[int, dict] = {}
        self._containers: dict[str, list[str]] = {}  # run key -> docker containers to remove on stop
        self._pod_owner: dict[str, str] = {}  # Fix #607: ortak servisin anahtari -> pod'u izleyen servisin anahtari
        self._envs: dict[str, dict[str, str]] = {}  # Fix #359: run key -> surecin son ortami (yerinde migrate icin)
        self._streamlit_keys: set[str] = set()  # Fix #467: betigi ayrica dogrulanacak kosular
        self._https_ports: dict[str, set[int]] = {}  # Fix #172: run key -> uygulamanin log'da bildirdigi yerel https portlari
        self._error_pages: dict[str, str] = {}  # Fix #839: run key -> 5xx sayfasinin soyledigi neden
        self._patient_since: dict[str, float] = {}  # Fix #837: run key -> yanit bekleyen sabirli istegin baslangici
        self._last_statuses: dict[str, int] = {}  # Fix #683: run key -> portun son HTTP yanit kodu
        self._server_errors: dict[str, int] = {}  # Fix #131: run key -> sunucunun israrla dondurdugu HTTP 5xx
        self._app_containers: dict[str, Optional[str]] = {}  # Fix #682: run key -> uygulama kapsayicisinin adi
        self.cache_volumes: dict[str, set[str]] = {}  # Fix #762: run id -> derleme birimleri
        self._started: dict[str, tuple[Path, float]] = {}  # Fix #139: run key -> (cwd, baslangic zamani)

    def _descendant_pids(self, root_pid: int) -> set[int]:
        """root_pid plus every process spawned beneath it (npm -> node, cargo -> app.exe, ...)."""
        tree = {root_pid}
        try:
            if os.name == "nt":
                out = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId) $($_.ParentProcessId)\" }"],
                    capture_output=True, text=True, timeout=15, check=False
                ).stdout
            else:
                out = subprocess.run(["ps", "-eo", "pid=,ppid="], capture_output=True, text=True, check=False).stdout
            pairs = [tuple(map(int, ln.split())) for ln in out.splitlines() if len(ln.split()) == 2]
        except Exception:
            return tree
        grew = True
        while grew:
            grew = False
            for pid, ppid in pairs:
                if ppid in tree and pid not in tree:
                    tree.add(pid)
                    grew = True
        return tree

    def discover_listening_ports(self, run_id: str) -> list[int]:
        """TCP ports opened by the run's process tree: finds apps that ignore the requested port."""
        proc = self._processes.get(run_id)
        if not proc or proc.poll() is not None:
            return []
        tree = self._descendant_pids(proc.pid)
        protected = port_guard.protected_ports()
        return sorted(
            port for port, entries in self._scan_all_tcp_listeners().items()
            if port not in protected and any(e["pid"] in tree for e in entries)
        )

    async def serves_page(self, port: int) -> bool:
        """Fix #663: the port answers with an HTML page (not an HMR socket or a JSON side endpoint)."""
        return await port_adoption.serves_page(port)

    def track_containers(self, run_id: str, names: list[str]) -> None:
        self._containers.setdefault(run_id, [])
        self._containers[run_id] = [n for n in self._containers[run_id] if n not in names] + list(names)

    def share_pod(self, run_id: str, owner: str) -> None:
        """Fix #607: `run_id` servisi `owner`in pod'unu kullanir (tasinan portlar); kapsayicilar yine `owner` ile durur."""
        self._pod_owner[run_id] = owner

    def release_previous(self, run_id: str) -> bool:
        """Fix #304: stop a still-registered previous attempt of this exact run key (its process and tracked containers).

        `start()` does this itself, but a retry starts its sidecar pod BEFORE `start()`; the old attempt's cleanup then
        removed the freshly created pod (`No such container: rr_pod_<name>`). Callers that bring up a pod first call
        this so the cleanup happens before, not after, the pod exists. No previous attempt -> False, nothing changes."""
        if run_id not in self._processes:
            return False
        self.stop(run_id)
        return True

    @staticmethod
    def _docker_container_name(cmd: list[str]) -> Optional[str]:
        """`docker ... --name X` / `--name=X` -> X; eksik/bos deger ya da docker disi komut -> None (Fix #102)."""
        if not cmd or cmd[0] != "docker":
            return None
        for i, arg in enumerate(cmd):
            if arg == "--name":
                value = cmd[i + 1] if i + 1 < len(cmd) else ""
                return value or None
            if arg.startswith("--name="):
                return arg[len("--name="):] or None
        return None

    def _remove_container(self, name: str) -> None:
        # Fix #150: Repo Runner'in rr_ konteynerleri anonim vendor birimi tasir; `docker rm -f` onu geride birakir,
        # `-v` yalniz bu konteynerin anonim birimlerini siler (adli birimlere ve genel temizlige dokunmaz).
        flags = ["-f", "-v"] if name.startswith("rr_") else ["-f"]
        subprocess.run(["docker", "rm", *flags, name], capture_output=True, check=False)
        sidecars.forget_pod(name)  # Fix #212: bu pod'un ana makine portlarini serbest birak

    def _get_process_names(self) -> dict[int, str]:
        """Returns a mapping of PID -> process image name on Windows/POSIX."""
        pid_map: dict[int, str] = {}
        if os.name == "nt":
            try:
                res = subprocess.run(
                    ["tasklist", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    check=False
                )
                reader = csv.reader(io.StringIO(res.stdout))
                for row in reader:
                    if len(row) >= 2:
                        try:
                            pid_map[int(row[1])] = row[0]
                        except ValueError:
                            pass
            except Exception:
                pass
        return pid_map

    def _get_pid_extended_info(self, pids: set[int]) -> dict[int, dict]:
        """
        Fetches ExecutablePath and CommandLine for the given PIDs (cached per PID).
        """
        missing = [p for p in pids if p > 0 and p not in self._pid_details_cache]
        if missing and os.name == "nt":
            try:
                import json
                filter_str = " OR ".join(f"ProcessId={p}" for p in missing[:25])
                ps_cmd = (
                    f"Get-CimInstance Win32_Process -Filter \"{filter_str}\" | "
                    "Select-Object ProcessId,Name,ExecutablePath,CommandLine | ConvertTo-Json -Compress"
                )
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False
                )
                raw = (res.stdout or "").strip()
                if raw:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        parsed = [parsed]
                    for item in parsed:
                        pid_val = int(item.get("ProcessId") or 0)
                        if pid_val > 0:
                            self._pid_details_cache[pid_val] = {
                                "executable_path": item.get("ExecutablePath") or "",
                                "command_line": item.get("CommandLine") or "",
                                "name": item.get("Name") or ""
                            }
            except Exception:
                pass
            for p in missing:
                self._pid_details_cache.setdefault(p, {"executable_path": "", "command_line": "", "name": ""})
        return {p: self._pid_details_cache.get(p, {}) for p in pids}

    def _scan_all_tcp_listeners(self) -> dict[int, list[dict]]:
        """
        Scans all TCP LISTENING sockets on the host and groups them by port.
        """
        port_map: dict[int, list[dict]] = {}
        if os.name == "nt":
            try:
                res = subprocess.run(
                    ["netstat", "-ano"],
                    capture_output=True,
                    text=True,
                    check=False
                )
                pid_names = self._get_process_names()
                pattern = re.compile(
                    r"^\s*TCP\s+(\S+):(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$",
                    re.IGNORECASE
                )
                for line in res.stdout.splitlines():
                    match = pattern.match(line)
                    if not match:
                        continue
                    addr, port_str, pid_str = match.group(1), match.group(2), match.group(3)
                    port_num = int(port_str)
                    pid = int(pid_str)
                    if pid <= 0:
                        continue
                    entries = port_map.setdefault(port_num, [])
                    if not any(e["pid"] == pid and e["address"] == addr for e in entries):
                        entries.append({
                            "pid": pid,
                            "process_name": pid_names.get(pid, "unknown"),
                            "address": f"{addr}:{port_num}"
                        })
            except Exception:
                pass
        return port_map

    def list_active_ports(self, min_port: int = 3000, max_port: int = 9999) -> list[dict]:
        """
        Lists active TCP listening ports within the development port range [min_port, max_port].
        """
        port_map = self._scan_all_tcp_listeners()
        protected = port_guard.protected_ports()
        relevant_ports = [p for p in sorted(port_map.keys()) if min_port <= p <= max_port]
        target_pids = {item["pid"] for p in relevant_ports for item in port_map[p]}
        ext_info = self._get_pid_extended_info(target_pids)

        results = []
        for port_num in relevant_ports:
            listeners = port_map[port_num]
            primary = listeners[0]
            p_ext = ext_info.get(primary["pid"], {})
            all_pids = sorted({item["pid"] for item in listeners})
            addresses = sorted({item["address"] for item in listeners})
            results.append({
                "port": port_num,
                "in_use": True,
                "pid": primary["pid"],
                "pids": all_pids,
                "process_name": primary["process_name"],
                "executable_path": p_ext.get("executable_path", ""),
                "command_line": p_ext.get("command_line", ""),
                "addresses": addresses,
                "is_protected": port_num in protected,
                "processes": listeners
            })
        return results

    def inspect_port(self, port: int) -> dict:
        """
        Inspects a single target port to see if it is occupied and suggests the next available port.
        """
        port_map = self._scan_all_tcp_listeners()
        listeners = port_map.get(port, [])
        in_use = len(listeners) > 0

        # Find next available port starting from max(8000, port + 1) if occupied
        protected = port_guard.protected_ports()
        suggested = port
        if in_use:
            candidate = max(8000, port + 1)
            while candidate in port_map or candidate in protected:
                candidate += 1
            suggested = candidate

        return {
            "port": port,
            "in_use": in_use,
            "is_protected": not port_guard.is_freeable_port(port)[0],
            "processes": listeners,
            "suggested_free_port": suggested
        }

    def _free_docker_port(self, port: int, log_cb: Optional[Callable[[str], None]] = None) -> None:
        """Portu Docker yayimliyorsa yalniz kendi rr_ kapsayicimizi kaldirir; Docker'in surecine dokunmaz.

        2026-12-24 10:02: 5173'u dinleyen com.docker.backend.exe'ye taskkill gitti, butun kapsayicilar durdu.
        """
        try:
            res = subprocess.run(
                ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],
                capture_output=True, text=True, timeout=15, check=False, stdin=subprocess.DEVNULL)
            names = res.stdout.split() if res.returncode == 0 else []
        except (OSError, subprocess.SubprocessError):
            names = []
        if not names or any(not n.startswith("rr_") for n in names):
            owner = ", ".join(names) or "bilinmiyor / unknown"
            raise PortBusyError(f"Port {port} is already in use by a Docker/WSL process (container: {owner}). Stop it or "
                                f"choose another port. / Port {port} Docker ya da WSL tarafından kullanılıyor.")
        for name in names:
            if log_cb:
                log_cb(f"[INFO] Port {port} is published by our container {name}. Removing it...")
            self._remove_container(name)

    def free_port(self, port: int, log_cb: Optional[Callable[[str], None]] = None) -> list[int]:
        """
        Ensures the target port is free before launching a new application.
        Terminates any lingering process occupying the target port on Windows/POSIX.
        Returns a list of terminated PIDs.
        """
        freeable, reason = port_guard.is_freeable_port(port)
        if not freeable:
            if log_cb:
                log_cb(f"[WARN] {reason}")
            return []

        killed_pids: list[int] = []
        if os.name == "nt":
            try:
                port_map = self._scan_all_tcp_listeners()
                listeners = port_map.get(port, [])
                protected_pids = port_guard.protected_pids()
                if any(port_guard.is_docker_process(item.get("process_name", "")) for item in listeners):
                    self._free_docker_port(port, log_cb)
                pids_to_kill = {
                    item["pid"]
                    for item in listeners
                    if item["pid"] > 4 and item["pid"] not in protected_pids
                    and not port_guard.is_docker_process(item.get("process_name", ""))
                }

                for pid in pids_to_kill:
                    if log_cb:
                        log_cb(f"[INFO] Port {port} is in use by PID {pid}. Releasing port...")
                    # Yalniz dinleyen PID, agac oldurme yok. Repo Runner'in baslattigi agaclar stop() ile kapanir.
                    subprocess.run(
                        ["taskkill", "/F", "/PID", str(pid)],
                        capture_output=True,
                        text=True,
                        check=False
                    )
                    killed_pids.append(pid)
            except PortBusyError:
                raise
            except Exception:
                pass
        return killed_pids

    def start(
        self,
        run_id: str,
        cmd: list[str],
        cwd: Path,
        log_cb: Optional[Callable[[str], None]] = None,
        extra_env: Optional[dict[str, str]] = None
    ) -> subprocess.Popen:
        if run_id in self._processes:
            self.stop(run_id)

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("PYTHONUTF8", "1")  # Fix #591: open()/read_text() Linux'taki gibi UTF-8 okur (Windows cp1252/cp1254)
        env.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
        env.setdefault("DOTNET_NOLOGO", "1")
        env.setdefault("DOTNET_ROLL_FORWARD", "LatestMajor")
        env.setdefault("ASPNETCORE_ENVIRONMENT", "Development")
        env.setdefault("DOTNET_ENVIRONMENT", "Development")
        # Tools like contentlayer resolve the project from $PWD, which would still point at Repo Runner itself
        env["PWD"] = str(cwd)
        env.pop("INIT_CWD", None)
        for k, v in posix_script_env().items():
            env.setdefault(k, v)
        if extra_env:
            env.update(extra_env)
        # Fix #212: yan servis portu baska bir pod yuzunden degistiyse, yerel uygulamanin env'i yeni porta baglanir
        # (extra_env ve cwd/.env icinde eski porta isaret eden girdiler; surec env'i .env dosyasindan once okunur).
        pod = self._containers.get(self._pod_owner.get(run_id, run_id), [])  # Fix #607: ortak pod
        moved = sidecars.port_overrides(pod)
        if moved:
            declared = {**sidecars.read_dotenv(Path(cwd) / ".env"), **(extra_env or {})}
            env.update(sidecars.remap_env(declared, moved))
            if sidecars.has_env_loopback_pod(pod):  # Fix #363: portsuz postgresql://localhost, redis://localhost
                env.update({k: v for k, v in sidecars.implicit_port_env(declared, moved).items() if k not in env or env[k] == declared.get(k)})
            # Fix #345: ayar dosyasi portu `os.getenv("X", "5432")` gibi ESKI port varsayilaniyla okuyorsa (env/.env'de
            # bildirilmemisse) o degisken yeni porta baglanir.
            env.update(sidecars.getenv_port_env(Path(cwd), moved, exclude=set(declared) | set(env)))
            if cmd and Path(str(cmd[0])).stem.lower() == "dotnet":  # Fix #325: appsettings ConnectionStrings -> env override
                env.update(sidecars.dotnet_connection_env(Path(cwd), moved))

        # Fix #367: bos `MONGO*_URL=` + pod'daki mongo yan servisi -> yerel uygulama bellek ici mongod'a dusmesin
        if sidecars.has_native_mongo_pod(pod):
            pod_env = sidecars.empty_mongo_url_env({**sidecars.read_dotenv(Path(cwd) / ".env"), **(extra_env or {})}, pod)
            env.update({k: v for k, v in pod_env.items() if not env.get(k)})

        # Strip leading KEY=VALUE env assignments (e.g. PORT=3000 npm start)
        actual_cmd = list(cmd)
        assigned: set[str] = set()
        while actual_cmd and "=" in actual_cmd[0] and not actual_cmd[0].startswith("-"):
            k, v = actual_cmd.pop(0).split("=", 1)
            if k.isidentifier():
                env[k] = sidecars.remap_env({k: v}, moved).get(k, v)  # onek, yukaridaki port duzeltmesini ezmesin
                assigned.add(k)
            else:
                actual_cmd.insert(0, f"{k}={v}")
                break

        actual_cmd, env, local_only = native_loopback.bind_locally(actual_cmd, env, assigned)
        if local_only and log_cb:
            log_cb(f"[INFO] Uygulama yalnız bu bilgisayara açılıyor (127.0.0.1, Fix #590); "
                   f"ağa açmak için {native_loopback.ALLOW_ENV}=1.")
        actual_cmd = resolve_node_cmd(actual_cmd)
        env.setdefault("COREPACK_ENABLE_DOWNLOAD_PROMPT", "0")
        # Fix #148: create-react-app ve benzerleri dev sunucusu acilinca tarayici sekmesi acar (mamgad/DVBLab,
        # 'VulnerableBank Login' sekmesi). Tarayiciyi Repo Runner kendi dugmesiyle acar; uygulama acmamali.
        env.setdefault("BROWSER", "none")
        env = with_corepack_shims(env)  # Fix #123: betik icindeki ic pnpm/yarn cagrilari
        env = native_tools.build_env(env)  # Fix #468: `cargo run`, `maturin develop`
        env = dotnet_culture.with_neutral_culture(actual_cmd, env, log_cb)  # Fix #797: tr-TR'de "integer".ToUpper() -> İNTEGER

        # Fix #46 (BatBadBut): CreateProcess .cmd/.bat'i cmd.exe ile calistirir; kacirmak guvenilmez, reddet.
        bad = unsafe_shim_args(actual_cmd)
        if bad:
            chars = " ".join(_shim_char_label(c) for c in bad)
            raise UnsafeShimArgsError(
                f"Güvenlik: .cmd kabuğuna giden argümanda izin verilmeyen karakter ({chars}). Komut çalıştırılmadı."
            )

        self._streamlit_keys.discard(run_id)
        if streamlit_health.is_streamlit(actual_cmd):  # Fix #467
            actual_cmd = streamlit_health.enable(actual_cmd, env)
            self._streamlit_keys.add(run_id)

        actual_cmd = loopback_forward.loopback_publish(actual_cmd)  # Fix #233: yayimlanan port yalniz 127.0.0.1'e
        name = self._docker_container_name(actual_cmd)
        self._app_containers[run_id] = name
        if name:  # Fix #804: tasan uygulama yalniz kendini dusurur, motoru dondurmaz
            actual_cmd = container_memory.limited(actual_cmd, container_memory.engine_memory())
        if volumes := build_volumes.names_in(actual_cmd):  # Fix #762: durdurunca silinecek derleme birimleri
            self.cache_volumes.setdefault(run_id.split(":", 1)[0], set()).update(volumes)
        forwarder = None
        if name:
            cports = loopback_forward.container_ports(actual_cmd)
            pod, pod_cports = sidecars.joined_app_ports(actual_cmd)  # Fix #932: pod'a katilan uygulama
            if cports and "--network" not in actual_cmd:
                forwarder = loopback_forward.LoopbackForwarder(
                    name, cports, lambda fwd, rid=run_id: self.track_containers(rid, [fwd]), log_cb)
            elif pod and pod_cports:  # yayim pod'dadir; yalniz uygulamanin kendi portlari, hedef ag = pod
                forwarder = loopback_forward.LoopbackForwarder(
                    name, pod_cports, lambda fwd, rid=run_id: self.track_containers(rid, [fwd]), log_cb, net=pod)
            # Killing the docker CLI leaves the container running: track it, and clear a stale one first
            self._remove_container(name)
            self.track_containers(run_id, [name])

        process = subprocess.Popen(
            actual_cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,  # interactive first-run prompts get EOF instead of hanging
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env
        )
        self._processes[run_id] = process
        self._envs[run_id] = dict(env)
        self._started[run_id] = (Path(cwd), time.time() - 1.0)

        self._https_ports.pop(run_id, None)
        # Fix #308: `-p H:C` yayiminda uygulamanin log'da https bildirdigi konteyner portu C ise ana makine portu H de https sayilir
        host_of = {c: h for h, c in loopback_forward.publish_pairs(actual_cmd)}
        if log_cb and process.stdout:
            def _stream_output():
                for line in iter(process.stdout.readline, ""):
                    if forwarder is not None:
                        forwarder.feed(line)
                    found = https_ports_from_log_line(line)
                    own_tls = serves_own_certificate(line)
                    if (found or own_tls) and not host_of:  # Fix #640: yan servisli kosuda yayim pod'dadir; docker'a yalniz https gorulunce sorulur
                        host_of.update(sidecars.joined_pod_ports(actual_cmd))
                    found = found | {host_of[p] for p in found if p in host_of} | (set(host_of.values()) if own_tls else set())
                    if found:
                        self._https_ports.setdefault(run_id, set()).update(found)
                    log_cb(line.rstrip())
                if process.stdout:
                    process.stdout.close()

            threading.Thread(target=_stream_output, daemon=True).start()

        return process

    def stop(self, run_id: str, children: bool = True) -> bool:
        """`children=False` (Fix #461): yalniz bu anahtar durur; ilk servisin anahtari kosunun kendi kimligi oldugundan
        normal durdurma `<kosu>:<servis>` anahtarli oteki servisleri de kapatir."""
        def mine(key: str) -> bool:
            return key == run_id or (children and key.startswith(f"{run_id}:"))

        keys_to_stop = [k for k in list(self._processes.keys()) if mine(k)]
        # Fix #102: surec kaydi olmayan (sidecar-only) anahtarlarin konteynerleri de temizlenir
        container_keys = [
            k for k in list(self._containers.keys())
            if mine(k) and k not in keys_to_stop
        ]
        if not keys_to_stop and not container_keys:
            return False

        for key in keys_to_stop:
            process = self._processes.get(key)
            if not process:
                continue
            try:
                if os.name == "nt":
                    # Agac oldurme (/T) yalniz burada: kayitli (Repo Runner'in baslattigi) surecler icin (Fix #44)
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                        capture_output=True,
                        check=False
                    )
                else:
                    process.terminate()
                    process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
            finally:
                self._processes.pop(key, None)
                self._envs.pop(key, None)
                for container in self._containers.pop(key, []):
                    self._remove_container(container)
        for key in container_keys:
            for container in self._containers.pop(key, []):
                self._remove_container(container)
        for key in keys_to_stop:
            self._pod_owner.pop(key, None)
            started = self._started.pop(key, None)
            # Temizlik butun repo klasorune bakar: ayni kosunun calisan baska servisi varsa onu da kapatirdi (ip-radar)
            base = key.split(":", 1)[0]
            if started and not any(k.split(":", 1)[0] == base for k in self._processes):
                from backend.services.orphan_sweep import sweep
                try:
                    sweep(*started)  # Fix #139: taskkill /T'den kacan torunlar
                except Exception:  # temizlik durdurmayi asla bozmamali
                    logger.exception("artik surec temizligi basarisiz")
        return True

    def has_sidecar(self, run_id: str) -> bool:
        """Fix #359: bu kosu anahtari icin Runner'in kurdugu (izlenen) yan servis kapsayicisi var mi."""
        return bool(self._containers.get(self._pod_owner.get(run_id, run_id)))

    def container_name(self, run_id: str) -> Optional[str]:
        """Fix #682: uygulamanin kendi kapsayicisi; yerel kosuda None."""
        return self._app_containers.get(run_id)

    def process_env(self, run_id: str) -> Optional[dict[str, str]]:
        """Fix #359: kayitli surecin baslatildigi son ortamin kopyasi (yan servis portu/adi eslenmis); yoksa None."""
        env = self._envs.get(run_id)
        return dict(env) if env else None

    def get_process(self, run_id: str) -> Optional[subprocess.Popen]:
        return self._processes.get(run_id)

    @staticmethod
    def _request_timeout(slow_steps: int, total: float, elapsed: float) -> float:
        """Fix #230: istek basina sure; ReadTimeout gorulmediyse 0.5 sn, sonra basamakli ve kalan toplam sureyle sinirli."""
        if slow_steps <= 0:
            return BASE_REQUEST_TIMEOUT_S
        step = SLOW_REQUEST_TIMEOUT_STEPS[min(slow_steps, len(SLOW_REQUEST_TIMEOUT_STEPS)) - 1]
        return max(BASE_REQUEST_TIMEOUT_S, min(step, total - elapsed))

    @staticmethod
    def _single_request_timeout(total: float, elapsed: float) -> httpx.Timeout:
        """Fix #850 (OregonDigital/OD2 d6b739b): ilk sayfasini hazirlayan sunucuya yanit gelene kadar TEK istek gider.
        Baglanti 0.5 sn'de kurulamazsa hata sayilir (kapali port hizli anlasilir); baglanti kurulduktan sonra yanit,
        kalan toplam sure ve en cok son basamak (300 sn) kadar beklenir. Eskiden 0.5/2/8/30 sn'de iptal edilip yeni istek
        yollaniyordu; iptal edilen istek sunucuda surdugunden gelistirme kipindeki Rails'te 3 es zamanli ilk istek sinif
        yukleme yarisina (LoadError, 500) girdi. Toplam sure ve kabul olcutu (2xx-4xx) degismedi."""
        read = min(SLOW_REQUEST_TIMEOUT_STEPS[-1], max(BASE_REQUEST_TIMEOUT_S, total - elapsed))
        return httpx.Timeout(read, connect=BASE_REQUEST_TIMEOUT_S)

    async def check_health(self, port: int, timeout_seconds: float = 5.0, run_id: Optional[str] = None) -> bool:
        urls = [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
        # Fix #172: uygulama bu portu https olarak bildirdiyse (log satiri) yerel https adresleri de denenir;
        # bildirmeyen projelerde url listesi ve davranis birebir ayni kalir.
        loop = asyncio.get_running_loop()
        start_time = loop.time()

        # Give process a tiny moment to start or fail on invalid args
        await asyncio.sleep(0.4)

        first_500: Optional[float] = None  # Fix #131: kesintisiz HTTP 500 serisinin baslangici
        slow_tls_steps = 0  # Fix #641: ayni basamaklar https icin (el sikisma da zaman asimina ugrayabilir)
        last_status: Optional[int] = None
        if run_id:
            self._server_errors.pop(run_id, None)
            self._last_statuses.pop(run_id, None)
            self._error_pages.pop(run_id, None)
        async with httpx.AsyncClient() as client:
            while (loop.time() - start_time) < timeout_seconds:
                if run_id and run_id in self._processes:
                    if self._processes[run_id].poll() is not None:
                        return False
                if run_id and self._patient_request_running(run_id, loop.time()):  # Fix #837
                    await asyncio.sleep(0.25)
                    continue
                for url in urls:
                    try:
                        res = await client.get(url, timeout=self._single_request_timeout(timeout_seconds, loop.time() - start_time))
                        last_status = res.status_code
                        if 200 <= res.status_code < 500:
                            if run_id and run_id in self._processes:
                                if self._processes[run_id].poll() is not None:
                                    return False
                            return True
                        if res.status_code >= 500 and run_id:
                            self._remember_error_page(run_id, res)
                        if res.status_code == 500:
                            first_500 = first_500 if first_500 is not None else loop.time()
                            if loop.time() - first_500 >= SERVER_ERROR_GRACE_S:
                                break
                        else:
                            first_500 = None
                    except httpx.ReadTimeout:
                        break  # Fix #850: istek tavana kadar beklendi; ayni anda ikinci adrese istek yigilmaz
                    except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError):
                        pass
                # Fix #642: https bildirimi bekleme SIRASINDA da gelebilir (konteynerde goc bitince); her turda yeniden bakilir
                https_urls = (
                    [f"https://127.0.0.1:{port}", f"https://localhost:{port}"]
                    if run_id and port in self._https_ports.get(run_id, ())
                    else []
                )
                for url in https_urls:
                    # tls_verify_for_host: sertifika dogrulamasi yalniz yerel adreste atlanir (asla uzakta)
                    host = url.split("://", 1)[1].rsplit(":", 1)[0]
                    try:
                        async with httpx.AsyncClient(verify=tls_verify_for_host(host)) as tls_client:
                            res = await tls_client.get(
                                url, timeout=self._request_timeout(slow_tls_steps, timeout_seconds, loop.time() - start_time))
                        last_status = res.status_code
                        if 200 <= res.status_code < 500:
                            if run_id and run_id in self._processes:
                                if self._processes[run_id].poll() is not None:
                                    return False
                            return True
                    except httpx.TimeoutException:
                        slow_tls_steps = min(slow_tls_steps + 1, len(SLOW_REQUEST_TIMEOUT_STEPS))
                        break  # ayni sunucuya ikinci adresten istek yigilmaz
                    except (httpx.ConnectError, httpx.HTTPError):
                        pass
                if first_500 is not None and loop.time() - first_500 >= SERVER_ERROR_GRACE_S:
                    break
                await asyncio.sleep(0.25)
        if run_id and last_status is not None:
            self._last_statuses[run_id] = last_status
        if run_id and last_status == 500:
            self._server_errors[run_id] = 500
        return False

    def _patient_request_running(self, run_id: str, now: float) -> bool:
        since = self._patient_since.get(run_id)
        return since is not None and now - since < PATIENT_ALONE_S

    def _remember_error_page(self, run_id: str, res: httpx.Response) -> None:
        if said := error_page.reason(res.headers.get("content-type", ""), res.text):
            self._error_pages[run_id] = said

    def error_page_reason(self, run_id: str) -> str:
        """Fix #839: son 5xx sayfasinin soyledigi neden; soylemediyse ''."""
        return self._error_pages.get(run_id, "")

    def running_seconds(self, run_id: str) -> float:
        """Fix #840: surecin baslangicindan beri gecen sure; bilinmiyorsa 0."""
        started = self._started.get(run_id)
        return max(0.0, time.time() - started[1]) if started else 0.0

    def preparing_page(self, run_id: str, limit_s: float) -> bool:
        """Fix #838: sunucu sabirli istegin baglantisini kabul etti, yaniti henuz hazirliyor (en cok `limit_s`)."""
        since = self._patient_since.get(run_id)
        return since is not None and PATIENT_CONNECT_S < asyncio.get_running_loop().time() - since < limit_s

    async def wait_answer(self, port: int, run_id: str) -> bool:
        """Fix #683: tek istek, okuma suresi sinirsiz (cagiran iptal eder). Kabul olcutu check_health ile ayni: 2xx-4xx."""
        async with httpx.AsyncClient() as client:
            while True:
                for url in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                    self._patient_since[run_id] = asyncio.get_running_loop().time()
                    try:
                        res = await client.get(url, timeout=httpx.Timeout(None, connect=PATIENT_CONNECT_S))
                    except httpx.HTTPError:
                        continue
                    finally:
                        self._patient_since.pop(run_id, None)
                    if 200 <= res.status_code < 500:
                        return True
                    self._last_statuses[run_id] = res.status_code
                    break
                await asyncio.sleep(PATIENT_RETRY_S)

    def last_status(self, run_id: str) -> Optional[int]:
        """Fix #683: portun son HTTP yanit kodu; hic yanit gelmediyse None."""
        return self._last_statuses.get(run_id)

    async def script_failed(self, port: int, run_id: str) -> bool:
        """Fix #467: kosu bir Streamlit uygulamasi ve betigi istisna atiyorsa True; oteki her durumda False."""
        return run_id in self._streamlit_keys and await streamlit_health.script_failed(port)

    def server_error(self, run_id: str) -> Optional[int]:
        """Fix #131: son saglik kontrolunde sunucu ayaktaydi ama israrla HTTP 500 dondu ise kodu, degilse None."""
        return self._server_errors.get(run_id)
