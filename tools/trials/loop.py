"""Gozetimsiz deneme dongusu: dondurulmus orneklemdeki repolari Repo Runner API'si uzerinden sirayla dener.

Her repo icin: /detect (sig klon + algilama) -> kapsam kontrolu -> kapsam iciyse /run -> saglik kontrolu
-> /stop -> temizlik. Sonuc results.jsonl'e tek satir olarak eklenir (asama, hata sinifi, sureler, commit).

- Dongu kendi backend'ini ayri bir portta ve ayri bir calisma klasorunde baslatir (kullanicinin
  projelerine karismaz). Depodaki HEAD degisince (yeni bir duzeltme commit'lenince) backend yeniden
  baslatilir; boylece her sonuc hangi kodla alindigini (commit) tasir.
- queue.txt'deki repolar (dogrulama icin yeniden denenecekler) orneklemden once islenir.
- Bos bellek ve disk esiklerin altina inerse beklenir/temizlenir. STOP dosyasi gorulunce dongu biter.

Kullanim: uv run python -m tools.trials.loop [--workers 2]
"""
import argparse
import ctypes
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.api.routes import CONTAINER_HEALTH_TIMEOUT_S  # noqa: E402
from backend.services.phase_marks import is_phase_line, merge as merge_phase_marks  # noqa: E402
from backend.services.late_health import promised_wait  # noqa: E402
from backend.services.build_progress import EXTEND_MARKER, STEP_S as EXTEND_STEP_S  # noqa: E402
from backend.services.companion_frontend import UI_HEALTH_S, UI_WAIT_MARKER  # noqa: E402
from backend.services import companion_frontend, root_verdict  # noqa: E402
from backend.services.detector import StackDetector  # noqa: E402
from backend.services.project_meta import ProjectMetaManager  # noqa: E402
from backend.services.scope import OUT_OF_SCOPE_REASONS  # noqa: E402
from backend.services.subdir_apps import FRONTEND_PORT  # noqa: E402
from tools.trials.alt_route import alt_route_evidence  # noqa: E402
from tools.trials.classify import classify_log, unique_log_name  # noqa: E402

DATA = ROOT / "docs" / "trial-runs"
HOME = Path.home() / ".repo-runner"
# C: dar; klonlar, paket onbellekleri ve gecici dosyalar REPO_RUNNER_TRIAL_ROOT'a (orn. D:/repo-runner-trials) alinir.
TRIAL_ROOT = Path(os.environ.get("REPO_RUNNER_TRIAL_ROOT") or HOME)
# Fix #896: klon yolunda `.repo-runner` gibi noktali klasor olmasin (Express 5 `sendFile` 404 verir)
WORKSPACE = (TRIAL_ROOT if TRIAL_ROOT != HOME else Path.home() / "repo-runner-trials") / "trial-ws"
CACHE_ROOT = TRIAL_ROOT / "cache"
LOG_DIR = HOME / "trial-logs"
API_PORT = 7199
DETECT_TIMEOUT_S = 420
RUN_TIMEOUT_S = 720  # temel sinir
PROGRESS_WINDOW_S = 60  # Fix #211: sinir dolunca son bu surede gunluge satir geldiyse sure bu kadar uzar
# Kesin ust sinir: urunun konteyner saglik suresi (routes.py, tek kaynak); daha uzun beklemenin anlami yok.
RUN_HARD_CAP_S = max(float(RUN_TIMEOUT_S), CONTAINER_HEALTH_TIMEOUT_S)
# Fix #280: urun, yerel denemeden sonra (ya da dogrudan) konteyner baslatinca saglik beklemesini KENDI suresiyle
# (CONTAINER_HEALTH_TIMEOUT_S) bastan sayar; dongu siniri bu andan itibaren ayni urun suresinden turetilir.
# Fix #741: cok servisli kosuda ayni satir "--> Step 4 [FRONTEND :5173]: Launching $ docker run" bicimindedir
CONTAINER_START_MARKER = re.compile(r"\s*(?:--> Step 4 \[[^\]]*\]: Launching )?\$ docker run")
# Urunun kurulum icin sure siniri yoktur; dongu siniri da ilerleyen bir kurulumu kesmemeli ve uzun kurulum uygulamanin
# acilma suresinden yememeli (2026-12-24: torch'un acilmasi 676-764 sn surdu, uygulamaya 100 sn kaldi).
# Cok servisli kosu satira servisi de yazar: "--> Step 4 [BACKEND :8308]: Launching" (TruePPM/trueppm 903 sn'de haksiz kesildi)
# Fix #792: urun 900 sn'yi yan servisler acildiktan SONRA, bu satirda saymaya baslar; `$ docker run` satirindan sayan dongu,
# yan servisler 60 sn'yi asinca urun beklemeyi uzatamadan kesiyordu (project-real-estate-laravel 658a627)
HEALTH_START_MARKER = "--> Performing port health check"
LAUNCH_MARKER = re.compile(r"\s*--> Step 4(?: \[[^\]]*\])?: Launching")
INSTALL_HARD_CAP_S = 1800.0  # yalniz durum "installing" iken ve gunluk ilerlerken
LAUNCH_BUDGET_S = 600.0  # baslatma satirindan itibaren uygulamaya en az bu kadar sure
POLL_S = 3
MIN_FREE_RAM_GB = 1.0
MIN_FREE_DISK_GB = 8
KEEP_FAILED_CLONES = 10  # 2026-12-17: 20 klon + Docker imajlari diski 2 GB'a indirdi
RESTART_EVERY = 40
LOG_TAIL = 60
UNKNOWN_FW = {"", "unknown", "generic_http"}
STATUS_STAGE = {"cloning": "detect", "analyzing": "detect", "installing": "install", "running": "start"}


# ---------------------------------------------------------------- saf yardimcilar (test edilir)

HEAVY_DIR_NAMES = {"node_modules", "target", ".venv", "venv", ".next", ".nuxt", ".gradle", "vendor", "bin", "obj"}


def timeout_step(elapsed: float, deadline: float, last_progress: float, extended: bool, *,
                 window: float = PROGRESS_WINDOW_S, cap: float = RUN_HARD_CAP_S) -> tuple[str, float, Optional[str]]:
    """Fix #211, saf karar: (eylem, yeni_son_sure, timeout_reason). Eylem 'wait' | 'extend' | 'cut'.

    Sure dolmadiysa bekler. Dolduysa ve son `window` sn'de gunluk buyuduyse (last_progress = son buyume ani)
    sureyi `window` kadar uzatir (cap'i asmadan). Ust sinira ulasildiysa 'cap', uzamadan kesildiyse 'base',
    uzadiktan sonra gunluk sustuysa 'silent'.
    """
    if elapsed < deadline:
        return "wait", deadline, None
    if elapsed >= cap:
        return "cut", deadline, "cap" if extended else "base"
    if elapsed - last_progress <= window:
        return "extend", min(deadline + window, cap), None
    return "cut", deadline, "silent" if extended else "base"


def wait_for_run(get_status, clock=time.monotonic, sleep=time.sleep, *, base: float = RUN_TIMEOUT_S,
                 poll: float = POLL_S, window: float = PROGRESS_WINDOW_S, cap: float = RUN_HARD_CAP_S,
                 install_cap: float = INSTALL_HARD_CAP_S, launch_budget: float = LAUNCH_BUDGET_S
                 ) -> tuple[dict, list[str], bool, Optional[str]]:
    """Calisan uygulamanin durumunu bekler. get_status() -> dict (httpx hatasinda None). Doner:
    (son durum, durum listesi, timed_out, timeout_reason)."""
    t0 = clock()
    statuses: list[str] = []
    st: dict = {}
    deadline = float(base)
    extended = False
    last_len = 0
    last_progress = 0.0
    in_container = False
    while True:
        elapsed = clock() - t0
        cap_now = max(cap, install_cap) if statuses and statuses[-1] == "installing" else cap
        action, deadline2, reason = timeout_step(elapsed, deadline, last_progress, extended, window=window, cap=cap_now)
        if action == "extend":
            deadline, extended = deadline2, True
            continue
        if action == "cut":
            return st, statuses, True, reason
        sleep(poll)
        got = get_status()
        if got is None:
            continue
        st = got
        s = str(st.get("status") or "")
        if not statuses or statuses[-1] != s:
            if statuses and statuses[-1] == "installing" and s == "running":
                # Fix #742: kurulum sinirinda biten kosu, baslatma satiri yazilamadan eski sinira takilmasin
                handover = clock() - t0 + 2 * window
                if handover > cap:  # sinirdan uzakta biten kurulumda davranis ayni kalir
                    deadline, extended, cap = max(deadline, handover), True, handover
            statuses.append(s)
        logs = [x for x in (st.get("logs") or []) if not is_phase_line(x)]  # Fix #918: [PHASE] olcumdur, ilerleme degil
        n = len(logs)
        if n > last_len:
            now = clock() - t0
            if any(isinstance(x, str) and LAUNCH_MARKER.match(x) for x in logs[last_len:]):
                launch_cap = now + launch_budget
                if launch_cap > deadline:
                    deadline, extended = launch_cap, True
                cap = max(cap, launch_cap)
            container_started = any(isinstance(x, str) and CONTAINER_START_MARKER.match(x) for x in logs[last_len:])
            in_container = in_container or container_started
            health_started = in_container and any(isinstance(x, str) and x.startswith(HEALTH_START_MARKER) for x in logs[last_len:])
            if container_started or health_started:
                # Konteyner (ilk ya da yeniden deneme) basladi: urunun saglik bekleme butcesi simdi basliyor (Fix #280).
                container_cap = now + CONTAINER_HEALTH_TIMEOUT_S + window
                if container_cap > deadline:
                    deadline, extended = container_cap, True
                cap = max(cap, container_cap)
            if any(isinstance(x, str) and x.lstrip().startswith(EXTEND_MARKER) for x in logs[last_len:]):
                extend_cap = now + EXTEND_STEP_S + window  # urun derleme surdugu icin beklemeyi uzatti; dongu onu izler
                if extend_cap > deadline:
                    deadline, extended = extend_cap, True
                cap = max(cap, extend_cap)
            promised = [s for x in logs[last_len:] if (s := promised_wait(x)) is not None]
            if promised:  # Fix #784/#836: urun "en cok N sn daha" dediyse dongu ondan once kesmez
                late_cap = now + max(promised) + window
                if late_cap > deadline:
                    deadline, extended = late_cap, True
                cap = max(cap, late_cap)
            if any(isinstance(x, str) and x.lstrip().startswith(UI_WAIT_MARKER) for x in logs[last_len:]):
                # Fix #740: arka uc zaten saglikli; kuroshiro d97ca43 arayuz beklenirken kesilip basarisiz yazildi
                ui_cap = now + UI_HEALTH_S + window
                if ui_cap > deadline:
                    deadline, extended = ui_cap, True
                cap = max(cap, ui_cap)
            last_len, last_progress = n, now
        if st.get("is_healthy") or s in ("failed", "stopped") or st.get("app_error") or st.get("health_timeout"):  # Fix #131, #138
            return st, statuses, False, None


# Fix #789: sayfayi yalniz tarayici gezinmesine veren uygulama (kromatv/kroma `accepts_html`) basliksiz istege 404 doner;
# urunun arayuz karari da ayni baslikla sorar
PAGE_HEADERS = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
ROOT_TIMEOUT_S = 60  # Fix #789: real-estate (Laravel, bagli klasor) kok sayfayi 20-35 sn'de veriyor; 10 sn'de kod kaydedilemedi


def root_statuses(st: dict, fallback_port: int) -> dict[str, Optional[int]]:
    """Calisan uygulamanin kok adresinin HTTP kodu (port -> kod; yanit yoksa None). Urun 2xx-4xx'i ayakta sayar;
    kok 404 donen "basari" (or. giris dosyasi olmayan kutuphanede `php -S`) olcumde ayirt edilebilsin diye kaydedilir."""
    ports = [str(p) for p in dict.fromkeys([st.get("port") or fallback_port, *(st.get("ports") or [])])]
    if page := st.get("open_path"):  # Fix #558: arayuz kokte degil, belgede yazan yolda ("8301/scout")
        ports.append(f"{st.get('port') or fallback_port}{page}")
    out: dict[str, Optional[int]] = {}
    for port in ports:
        address = port if "/" in port else f"{port}/"
        out[port] = None
        # Node gelistirme sunuculari yalniz ::1 dinleyebilir; urunun saglik denetimi de localhost'u dener
        for base in ("http://127.0.0.1", "http://localhost", "https://127.0.0.1", "https://localhost"):
            try:
                # Yalniz yerel adres: kendinden imzali sertifika dogrulanmaz
                code = httpx.get(f"{base}:{address}", timeout=ROOT_TIMEOUT_S, verify=False, headers=PAGE_HEADERS).status_code
                if out[port] is None or code < 400:
                    out[port] = code
                # Fix #890: kullaniciya `localhost` adresi verilir; Host basligini denetleyen uygulama 127.0.0.1'e 404 doner
                if out[port] == 400:  # Fix #895: Go'nun TLS sunucusu http istegine 400 doner; https de sorulur
                    continue
                if out[port] != 404 or base != "http://127.0.0.1":
                    break
            except httpx.HTTPError:
                continue
    return out


def published_ports(st: dict, fallback_port: int) -> set[int]:
    """Fix #893: bizim yayimladigimiz portlar (kosu portu, `ports`, servis portlari); yonlendirme hedefi yalniz bunlardan biriyse sorulur."""
    raw = [st.get("port") or fallback_port, *(st.get("ports") or []), *(s.get("port") for s in st.get("services") or [])]
    return {int(p) for p in raw if str(p).isdigit()}


def failing_roots(st: dict, roots: dict[str, Optional[int]]) -> dict[int, int]:
    """Fix #779: basari yazilan COK SERVISLI kosuda koku 5xx olculen web servisleri (port -> kod). Arka uc rolu sayilmaz
    (Fix #323); belgedeki sayfasi (`open_path`) acilan port da sayilmaz. Tek servisli kosunun olcutu saglik denetimidir."""
    services = st.get("services") or []
    if len(services) < 2:
        return {}
    backends = {str(s.get("port")) for s in services if s.get("role") == "backend"}
    pages = {k.split("/", 1)[0] for k, code in roots.items() if "/" in k and code is not None and code < 500}
    return {int(p): code for p, code in roots.items()
            if "/" not in p and p not in backends | pages and code is not None and code >= 500}


def failing_redirects(st: dict, roots: dict[str, Optional[int]]) -> dict[int, int]:
    """Fix #803: koku 3xx olculen web servisleri (port -> kod); #779 yalniz 5xx koku ve cok servisli kosuyu kapsiyordu
    (early-years cbbe641: tek servis, `/` 302 -> `/maintenance` -> 500, basari yazilmisti). Arka uc rolu (Fix #323) ve belgedeki
    sayfasi (`open_path`) acilan port sayilmaz. Yalniz SIKILASTIRIR: yonlendirmenin vardigi sayfa 5xx degilse karar degismez."""
    services = st.get("services") or []
    backends = {str(s.get("port")) for s in services if s.get("role") == "backend"} if len(services) > 1 else set()
    pages = {k.split("/", 1)[0] for k, code in roots.items() if "/" in k and code is not None and code < 500}
    return {int(p): code for p, code in roots.items()
            if "/" not in p and p not in backends | pages and code is not None and 300 <= code < 400}


_SKIPPED_REDIRECT = re.compile(r"^\[HEALTH\] redirect \d+ -> (\S+) -> hedef dış/yayımlanmamış port, sorulmadı$")


def redirect_external(proof: list[str]) -> Optional[str]:
    """Fix #902: #893 satirlari arasinda hedefi dis host ya da yayimlanmamis port olanlarin `host:port` listesi (virgullu),
    yoksa None. Yalniz kanit: basari olcutu degismez; kapanista supheli basariyi ayirmak icindir."""
    found: list[str] = []
    for line in proof:
        if not (m := _SKIPPED_REDIRECT.match(line)):
            continue
        try:
            u = urlsplit(m[1])
            port = u.port or {"http": 80, "https": 443}.get(u.scheme)
        except ValueError:
            continue
        if u.hostname and port and f"{u.hostname}:{port}" not in found:
            found.append(f"{u.hostname}:{port}")
    return ",".join(found) or None


def published_image_evidence(logs: list[str]) -> Optional[dict]:
    """Fix #943: gunlukte `[FALLBACK] yayimlanmis imaj, HEAD kaynagi degil: <imaj> (olusturulma: <tarih>)` varsa
    {"not": MARK, "image", "created"} (tarih yoksa 'bilinmiyor'); yoksa None. Yalniz kanit: basari olcutu degismez."""
    from backend.services.published_image_fallback import MARK, UNKNOWN_DATE
    pat = re.compile(rf"^\[FALLBACK\] {re.escape(MARK)}: (\S+)(?: \(oluşturulma: (.+)\))?$")
    found: Optional[dict] = None
    for line in logs:
        if m := pat.match(line.strip()):
            found = {"not": MARK, "image": m[1], "created": m[2] or (found or {}).get("created") or UNKNOWN_DATE}
    return found


_FAILED_SERVICE = re.compile(r"\[ERROR\] (.+?) failed to respond on port :(\d+)")


def failed_services(logs: list[str]) -> list[str]:
    """Cok servisli kosuda acilmayan servisler. Urun tek servis acilinca basari yazar; kismi basari ayirt edilsin."""
    return [f"{m.group(1)}:{m.group(2)}" for ln in logs if (m := _FAILED_SERVICE.search(ln))]


def heavy_dirs(root: Path, depth: int = 2) -> list[Path]:
    """Kok ve alt klasorlerde (depth seviyeye kadar) bagimlilik/derleme klasorleri; .git'e girilmez."""
    out: list[Path] = []
    level = [root]
    for _ in range(depth + 1):
        nxt = []
        for d in level:
            try:
                children = [c for c in d.iterdir() if c.is_dir() and not c.is_symlink() and c.name != ".git"]
            except OSError:
                continue
            for c in children:
                (out if c.name in HEAVY_DIR_NAMES else nxt).append(c)
        level = nxt
    return out

def scope_verdict(detect: dict) -> tuple[str, Optional[str]]:
    """/detect yanitindan: ('out_of_scope', fw) | ('unknown', fw) | ('in_scope', fw)."""
    fw = detect.get("framework") or ""
    if fw in OUT_OF_SCOPE_REASONS:
        return "out_of_scope", fw
    services = detect.get("services") or []
    has_cmd = bool(detect.get("run_command")) or any(s.get("run_command") for s in services if isinstance(s, dict))
    if fw in UNKNOWN_FW or not has_cmd:
        return "unknown", fw or None
    return "in_scope", fw


LOG_STAGES = [("--> Step 4", "start"), ("--> Step 3", "install"), ("--> Step 2", "detect"), ("--> Step 1", "detect")]


def stage_of(statuses: list[str], timed_out: bool, logs: Optional[list[str]] = None) -> str:
    """Basarisizligin asamasi: pipeline'in gunluge yazdigi en ileri adim, yoksa gorulen son durum.

    Surec iki yoklama arasinda bitebildigi icin durum listesi ara asamalari kacirabilir; gunluk kesindir.
    Calisirken zaman asimi = saglik yaniti yok.
    """
    stage = None
    for marker, name in LOG_STAGES:
        if any(line.startswith(marker) for line in logs or []):
            stage = name
            break
    if stage is None:
        last = next((s for s in reversed(statuses) if s in STATUS_STAGE), "cloning")
        stage = STATUS_STAGE[last]
    if timed_out and stage == "start":
        return "health"
    return stage


def failure_class(logs: list[str], stage: str, timed_out: bool) -> str:
    """Ham hata sinifi. Fix #213: sure asimi sinifi ezmez (eskiden timeout_<asama> ham sinifin yerine yazilirdi);
    sure asimi `timed_out` + `timeout_reason` (Fix #211) alanlarinda ayri tutulur. `timed_out` imza uyumu icindir."""
    return classify_log(logs, stage)


# Fix #213: eskiden bu siniflar zaman asiminda timeout_<asama> olarak ezilir ve ust sinifta arac_siniri sayilirdi.
# Sinif artik ham kalir; ama oranlarin tanimi degismesin diye zaman asimli ve bu siniflardan biri olan kayit
# ust sinifta yine arac_siniri sayilir (zaman asimina ugrayan kosunun logundaki "veritabani yok" eslesmesi,
# insan girdisi gerektigine kanit degildir). Sayiyi iyilestirmek icin degil, olcutu sabit tutmak icindir.
TIMEOUT_COUNTED_AS_TOOL = ("install_other", "no_health_response", "start_other")


def counted_superclass(rec: dict, superclass_fn=None, start_subclasses=None) -> str:
    """Rapor sayimlarinda kullanilan ust sinif (Fix #213). Ham sinif `rec["class"]` degismez."""
    from tools.trials.classify import START_SUBCLASSES, superclass
    sc = (superclass_fn or superclass)
    cls = rec.get("class")
    masked = set(TIMEOUT_COUNTED_AS_TOOL) | set(START_SUBCLASSES if start_subclasses is None else start_subclasses)
    if rec.get("timed_out") and cls in masked:
        return sc(f"timeout_{rec.get('stage')}")
    return sc(cls)


def done_keys(results_path: Path) -> set[str]:
    """Orneklemden daha once denenmis repolar (yeniden deneme kayitlari sayilmaz)."""
    keys: set[str] = set()
    if not results_path.exists():
        return keys
    for line in results_path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("source") == "sample":
            keys.add(rec["repo"].lower())
    return keys


def pop_queue(queue_path: Path) -> Optional[str]:
    if not queue_path.exists():
        return None
    lines = [ln.strip() for ln in queue_path.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    if not lines:
        return None
    queue_path.write_text("\n".join(lines[1:]) + ("\n" if lines[1:] else ""), encoding="utf-8")
    return lines[0]


# ---------------------------------------------------------------- ortam

class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def free_ram_gb() -> float:
    if os.name != "nt":
        return 99.0
    st = _MemStatus()
    st.dwLength = ctypes.sizeof(_MemStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
    return st.ullAvailPhys / 2**30


def free_disk_gb() -> float:
    """Ev dizini (Docker diski ayni suruculer) ile deneme kokunun bulundugu surucuden bos alani az olani."""
    roots = {HOME.anchor or str(HOME), TRIAL_ROOT.anchor or str(TRIAL_ROOT)}
    return min(shutil.disk_usage(r).free for r in roots) / 2**30


def cache_env(root: Path) -> dict:
    """Denemelerin paket onbellekleri ve gecici dosyalari icin ortam degiskenleri (hepsi root altinda)."""
    names = {"npm_config_cache": "npm", "npm_config_store_dir": "pnpm-store", "YARN_CACHE_FOLDER": "yarn",
             "UV_CACHE_DIR": "uv", "PIP_CACHE_DIR": "pip", "NUGET_PACKAGES": "nuget", "GOMODCACHE": "gomod",
             "GOCACHE": "gobuild", "GRADLE_USER_HOME": "gradle", "TEMP": "tmp", "TMP": "tmp"}
    return {k: str(root / v) for k, v in names.items()}


def git_head() -> str:
    """backend/ klasorune dokunan son commit: denemeyi etkileyen kod surumu.

    Veri/gunluk commit'leri backend'i yeniden baslatmaz (yeniden baslatma suren denemelerin bitmesini bekler).
    """
    out = subprocess.run(["git", "log", "-1", "--format=%h", "--", "backend"], cwd=ROOT, capture_output=True,
                         text=True, stdin=subprocess.DEVNULL, check=False)
    return out.stdout.strip() or "unknown"


def _rm_readonly(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> None:
    if path.exists() and WORKSPACE in path.parents:
        # Fix #880: Linux kapsayicisi noktayla biten ad yazabilir (Hugo `posts.`); Windows bunu yalniz uzun yol onekiyle siler
        full = f"\\\\?\\{path.resolve()}" if os.name == "nt" else path
        shutil.rmtree(full, onerror=_rm_readonly)


def workspace_name(full_name: str) -> str:
    """Urunun klon klasoru adi: `coredns/coredns.io` -> `coredns_io`."""
    return ProjectMetaManager.parse_repo_info(f"https://github.com/{full_name}")[0]


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, stdin=subprocess.DEVNULL,
                   check=False)


def run_tree_timeout(cmd: list[str], timeout: float, **kw) -> Optional[int]:
    """subprocess.run gibi, ama zaman asiminda tum agac oldurulur ve cikti borusu beklenmez.

    07:04: corepack.CMD -> node -> pnpm-native zincirinde run(timeout=300) yalniz cmd.exe'yi oldurdu; pnpm-native
    oksuz kalip depo kilidini tutmaya devam etti. Cikti DEVNULL'a gider (boru torunlar yuzunden kapanmaz).
    """
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **kw)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
        return None


def remove_trial_containers() -> None:
    if not shutil.which("docker"):
        return
    try:
        ids = subprocess.run(["docker", "ps", "-aq", "--filter", "name=^rr_"], capture_output=True, text=True,
                             timeout=30, stdin=subprocess.DEVNULL, check=False).stdout.split()
        if ids:
            # Fix #150: -v anonim vendor birimlerini de siler; filtre ^rr_ ile adi rr_ ile baslayanlarla sinirli
            subprocess.run(["docker", "rm", "-f", "-v", *ids], capture_output=True, timeout=120,
                           stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def log(msg: str) -> None:
    line = f"{time.strftime('%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with (LOG_DIR / "loop.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# ---------------------------------------------------------------- backend

CACHE_PRUNE_EVERY_S = 1200
# 2026-12-17 05:26: pnpm deposu 15 dakikada 7,5 -> 10,1 GB, NuGet 1,8 -> 4,2 GB buyudu; klon silmek yetmedi.
# Budama yalniz suren deneme yokken yapilir (pnpm install sirasinda depo budanmasin). uv kilidini dongu tuttugu
# icin uv onbellegi budanamaz.
# 06:17 kritik modda suren denemelerle birlikte calisan 'pnpm store prune' asili kaldi ve depo kilidini tuttu;
# ardindan baslayan iki 'pnpm install' 12 dakika bekleyip zaman asimina ugradi. Paket yoneticisi depolari yalniz
# suren deneme yokken budanir; kritik modda yalniz kurulumlarla kilit paylasmayan NuGet ve pip temizlenir.
CACHE_PRUNE_CMDS = (
    ["npm", "cache", "clean", "--force"],
    ["dotnet", "nuget", "locals", "all", "--clear"],
)
SAFE_WHILE_BUSY = ("dotnet",)
# 'pnpm store prune' 10 GB'lik depoda iki kez 300 sn'yi asti ve kilit birakti; yalniz guncel katmani (v11) gorur,
# v3/v10 katmanlari hic budanmaz. Bunun yerine bostayken onbellek klasorleri silinir (indirmeyle yeniden olusur).
CACHE_DIRS = tuple(Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / d
                   # pip: uv ortaminda pip modulu yok, `pip cache purge` hic calismiyordu (2026-12-25: 6,3 GB birikti)
                   for d in ("pnpm/store", "pnpm-cache", "pip/cache", "Yarn/Cache")) + ((CACHE_ROOT,) if TRIAL_ROOT != HOME else ())
PRUNE_TIMEOUT_S = 300


def prune_caches(busy: bool = False) -> None:
    before = free_disk_gb()
    env = {**os.environ, "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0"}
    for cmd in CACHE_PRUNE_CMDS:
        if busy and cmd[0] not in SAFE_WHILE_BUSY:
            continue
        exe = shutil.which(cmd[0]) or cmd[0]
        try:
            if run_tree_timeout([exe, *cmd[1:]], PRUNE_TIMEOUT_S, env=env, cwd=str(WORKSPACE.parent)) is None:
                log(f"onbellek budama zaman asimi, agac olduruldu ({' '.join(cmd[:3])})")
        except OSError as exc:
            log(f"onbellek budama atlandi ({' '.join(cmd[:3])}): {exc}")
    if not busy:  # kurulum suren bir denemenin altindan depo cekilmesin
        for d in CACHE_DIRS:
            shutil.rmtree(d, ignore_errors=True)
        if TRIAL_ROOT != HOME:  # backend'in TEMP'i burada; silinince arac gecici dosya acamaz
            (CACHE_ROOT / "tmp").mkdir(parents=True, exist_ok=True)
    log(f"onbellekler budandi: {before:.1f} -> {free_disk_gb():.1f} GB")


CRITICAL_DISK_GB = 5
# Varsayilan arac imajlari silinmez (her denemede yeniden cekilmesinler)
KEEP_IMAGES = {"ruby:3", "ruby:3.3", "golang:1", "rust:1", "maven:3-eclipse-temurin-21", "gradle:8-jdk21",
               "composer:2", "hugomods/hugo:exts", "alpine:3", "postgres:16-alpine", "redis:7-alpine"}
SESSION_START_UTC = "2026-12-16 20:58"  # dongunun ilk denemesi (yerel 23:58); oncesinde cekilen imajlar kullanicinin


def stale_trial_images(rows: list[str], in_use: set[str], since_utc: str = SESSION_START_UTC) -> list[str]:
    """rows: 'repo:tag LastTagTime' satirlari. Bu oturumda cekilmis, kullanilmayan, koruma listesinde olmayanlar."""
    out = []
    for row in rows:
        parts = row.split(" ", 1)
        if len(parts) != 2 or parts[0] in ("<none>:<none>", "") or parts[0] in KEEP_IMAGES or parts[0] in in_use:
            continue
        if parts[1][:16] >= since_utc:
            out.append(parts[0])
    return out


def prune_trial_images() -> None:
    def docker(*args: str) -> str:
        try:
            return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=300,
                                  stdin=subprocess.DEVNULL, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
    ids = docker("images", "-q").split()
    if not ids:
        return
    rows = docker("image", "inspect", "--format", "{{index .RepoTags 0}} {{.Metadata.LastTagTime}}", *sorted(set(ids)))
    in_use = set(docker("ps", "--format", "{{.Image}}").split())
    stale = stale_trial_images([r for r in rows.splitlines() if r.strip()], in_use)
    if stale:
        docker("rmi", *stale)
        log(f"{len(stale)} deneme imaji silindi: {', '.join(stale[:8])}{' ...' if len(stale) > 8 else ''}")


ROOMY_DISK_GB = 14  # bunun ustunde taban imajlari onbellekte kalir (yeniden indirme pahali)
DOCKER_CLEAN_TIMEOUT_S = 60
# Fix #816 (shipkeepdev/shipkeep cbbe641): oteki deneme biterken yapilan temizlik, bu denemenin az once indirdigi ama henuz
# baslatmadigi uc imaji sildi ("Pulled" -> "No such image"). Yeni indirilen imaj bu sure boyunca silinmez.
FRESH_IMAGE_MIN = 15


CLEAN_ANYWAY_GB = 10  # yer bunun altindaysa suren indirmeye ragmen temizlenir


def another_is_pulling(others: list[str], containers: list[str]) -> bool:
    """Suren denemelerden biri uygulama kapsayicisini henuz acmadi: imaj indiriyor olabilir. `docker image prune` o sirada
    calisinca inen katman kaybolur (stapi 22c0bd1: `failed commit on ref`, temizlikten 10 sn sonra)."""
    def started(name: str) -> bool:
        prefix = f"rr_{re.sub(r'[^a-z0-9]', '', name.split('/')[-1].lower())[:30]}_"
        return any(c.startswith(prefix) for c in containers)
    return any(not started(n) for n in others)


def without_fresh_images(rows: list[str], now: datetime) -> list[str]:
    """Son FRESH_IMAGE_MIN dakikada indirilen imajlarin satirlari cikarilir (LastTagTime UTC'dir)."""
    limit = (now.astimezone(timezone.utc) - timedelta(minutes=FRESH_IMAGE_MIN)).strftime("%Y-%m-%d %H:%M")
    return [r for r in rows if r.partition(" ")[2][:16] < limit]


def finished_trial_images(rows: list[str], in_use: set[str], repo_dir_name: str, roomy: bool) -> list[str]:
    """Biten denemeden sonra silinebilecek imajlar: kendi derledigi `rr_<ad>`; yer daraldiysa kullanilmayan tabanlar da.
    Oteki denemenin derledigi ama henuz baslatmadigi `rr_*` imajina dokunulmaz."""
    own = "rr_" + re.sub(r"[^a-z0-9]", "", repo_dir_name.lower())[:24]
    stale = stale_trial_images(rows, in_use)
    return [i for i in stale if (i.startswith(own) if i.startswith("rr_") else not roomy)]


def compose_leftovers(rows: list[str], workspace: Path) -> list[str]:
    """rows: 'id<TAB>compose calisma klasoru'. Yalniz bu denemenin klasorunden acilmis kapsayicilar."""
    root = os.path.normcase(os.path.abspath(workspace))
    out = []
    for row in rows:
        cid, _, folder = row.partition("\t")
        where = os.path.normcase(os.path.abspath(folder.strip())) if folder.strip() else ""
        if where == root or where.startswith(root + os.sep):
            out.append(cid)
    return out


def remove_compose_leftovers(workspace: Path) -> None:
    """Fix #832 (shipkeepdev/shipkeep): `pnpm dev` kendi `docker compose up -d` komutunu calistirir; uygulama durdurulunca dort
    kapsayici acik kalip sonraki denemelerin bellegini tuketiyordu."""
    def docker(*args: str) -> str:
        try:
            return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=DOCKER_CLEAN_TIMEOUT_S,
                                  encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, check=False).stdout or ""
        except (OSError, subprocess.SubprocessError):
            return ""
    rows = docker("ps", "-a", "--filter", "label=com.docker.compose.project", "--format",
                  '{{.ID}}\t{{.Label "com.docker.compose.project.working_dir"}}').splitlines()
    if left := compose_leftovers(rows, workspace):
        docker("rm", "-f", "-v", *left)
        log(f"{workspace.name}: denemeden kalan {len(left)} compose kapsayicisi kaldirildi")


def release_docker_space(repo_dir_name: str, others: tuple[str, ...] = ()) -> None:
    """Silinen imajin yeri Docker diskinin icinde yeniden kullanilir: disk her 10-15 dakikada bir dolup sifirlanmasin
    (2026-12-24: 1,5 saatte dort sifirlama, her birinde donguyu durduran bekleme)."""
    def docker(*args: str) -> str:
        try:
            return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=DOCKER_CLEAN_TIMEOUT_S,
                                  encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
    if others and free_disk_gb() >= CLEAN_ANYWAY_GB and another_is_pulling(list(others), docker("ps", "--format", "{{.Names}}").split()):
        return
    ids = docker("images", "-q").split()
    if not ids:
        return
    rows = docker("image", "inspect", "--format", "{{if .RepoTags}}{{index .RepoTags 0}} {{.Metadata.LastTagTime}}{{end}}",
                  *sorted(set(ids))).splitlines()
    in_use = set(docker("ps", "-a", "--format", "{{.Image}}").split())
    in_use |= {f"{i}:latest" for i in in_use if ":" not in i}
    settled = without_fresh_images([r for r in rows if r.strip()], datetime.now(timezone.utc))
    if stale := finished_trial_images(settled, in_use, repo_dir_name, free_disk_gb() >= ROOMY_DISK_GB):
        docker("rmi", *stale)
    docker("image", "prune", "-f")
    docker("builder", "prune", "-f", "--filter", "until=15m")  # suren derlemenin katmanlari yeni oldugu icin kalir


def port_owner_pids(port: int) -> set[int]:
    """Portu LISTEN durumunda tutan PID'ler (netstat; psutil gerekmez)."""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=30,
                             stdin=subprocess.DEVNULL, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].rsplit(":", 1)[-1] == str(port):
            if parts[4].isdigit() and int(parts[4]) not in (0, os.getpid()):
                pids.add(int(parts[4]))
    return pids


class Backend:
    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self.commit = ""
        self.served = 0

    def start(self) -> None:
        self.stop()
        # 2026-12-17 04:13: dongu sureci olduruldugunde cocuk backend yasamaya devam etti; yeni backend porta
        # baglanamadi ama saglik kontrolu eskisinden yanit aldi (Fix #136-#138 devreye girmedi). Portu once bosalt.
        for pid in port_owner_pids(API_PORT):
            log(f"port {API_PORT} eski surecte (pid {pid}); kapatiliyor")
            kill_tree(pid)
        env = {**os.environ, "REPO_RUNNER_WORKSPACE_DIR": str(WORKSPACE), "PYTHONIOENCODING": "utf-8"}
        if TRIAL_ROOT != HOME:
            env.update(cache_env(CACHE_ROOT))
            Path(env["TEMP"]).mkdir(parents=True, exist_ok=True)
        out = (LOG_DIR / "backend.log").open("a", encoding="utf-8")
        self.commit = git_head()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
            cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(60):
            if self.proc.poll() is not None:
                raise RuntimeError(f"backend sureci cikti (kod {self.proc.returncode}); backend.log'a bakin")
            if self.healthy():
                self.served = 0
                log(f"backend hazir (commit {self.commit}, pid {self.proc.pid})")
                return
            time.sleep(1)
        raise RuntimeError("backend 60 sn icinde ayaga kalkmadi")

    def healthy(self) -> bool:
        try:
            return httpx.get(f"http://127.0.0.1:{API_PORT}/api/health", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            kill_tree(self.proc.pid)
        self.proc = None
        remove_trial_containers()


# ---------------------------------------------------------------- tek repo denemesi

def extra_service_ports(det: dict, own_port: int) -> set[int]:
    """Cok servisli reponun, isciye ozel port disindaki sabit portlari (on yuz hep 5173)."""
    return {s["port"] for s in det.get("services") or []
            if isinstance(s, dict) and s.get("port") and s.get("enabled", True)} - {own_port}


def late_frontend_ports(det: dict, own_port: int) -> set[int]:
    """Fix #555 eki: tek servisli arka ucun arayuzu sonradan acilabilir; `det` onu bilmez, portu yine de ayrilir."""
    path = det.get("path")
    if not path or len(det.get("services") or []) > 1:
        return set()
    try:
        ui = companion_frontend.plan(Path(path), Path(path), own_port, StackDetector().analyze)
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("arayuz portu okunamadi: %s", exc)
        return {FRONTEND_PORT}
    return {ui.port} - {own_port} if ui else set()


class PortLeases:
    """Ayni sabit portu isteyen iki deneme ayni anda kosmaz: biri otekinin on yuzunu kapatiyor ya da saglik
    kontrolune otekinin sayfasi yanit veriyordu. Portlar topluca alinir, bu yuzden kilitlenme olmaz."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._held: set[int] = set()

    @contextmanager
    def hold(self, ports: set[int]):
        with self._cond:
            self._cond.wait_for(lambda: not (self._held & ports))
            self._held |= ports
        try:
            yield
        finally:
            with self._cond:
                self._held -= ports
                self._cond.notify_all()


PORT_LEASES = PortLeases()


class Trial:
    def __init__(self, client: httpx.Client, port: int, commit: str) -> None:
        self.c = client
        self.port = port
        self.commit = commit

    def run(self, item: dict, source: str) -> dict[str, Any]:
        url = item["url"]
        rec: dict[str, Any] = {
            "repo": item["full_name"], "source": source, "commit": self.commit, "at": time.time(),
            "topic": item.get("topic"), "ecosystem": item.get("ecosystem"), "stars": item.get("stars"),
            "stars_bin": item.get("stars_bin"),
        }
        if source == "rerun":
            # Dogrulama denemesi taze klonla yapilir: eski klon duzeltmeden onceki haliyle kalmis olabilir.
            remove_tree(WORKSPACE / workspace_name(item["full_name"]))
        t0 = time.monotonic()
        try:
            resp = self.c.post("/detect", json={"repo_url": url, "port": self.port}, timeout=DETECT_TIMEOUT_S)
        except httpx.HTTPError as exc:
            return {**rec, "verdict": "error", "stage": "detect", "class": classify_log([str(exc)], "detect"),
                    "detail": str(exc)[:300], "detect_s": round(time.monotonic() - t0, 1)}
        rec["detect_s"] = round(time.monotonic() - t0, 1)
        if resp.status_code != 200:
            detail = resp.text[:500]
            return {**rec, "verdict": "error", "stage": "detect", "class": classify_log([detail], "detect"),
                    "detail": detail}
        det = resp.json()
        rec.update(framework=det.get("framework"), run_command=det.get("run_command"),
                   install_command=det.get("install_command"), path=det.get("path"),
                   services=len(det.get("services") or []))
        verdict, _ = scope_verdict(det)
        if verdict != "in_scope":
            return {**rec, "verdict": verdict}
        with PORT_LEASES.hold(extra_service_ports(det, self.port) | late_frontend_ports(det, self.port)):
            return self._run(rec, url, det)

    def _run(self, rec: dict, url: str, det: dict) -> dict[str, Any]:
        t0 = time.monotonic()
        body = {"repo_url": url, "port": self.port, "services": det.get("services") or None}
        try:
            rid = self.c.post("/run", json=body, timeout=60).json()["run_id"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            return {**rec, "verdict": "error", "stage": "start", "class": "api_error", "detail": str(exc)[:300]}
        def get_status() -> Optional[dict]:
            try:
                return self.c.get(f"/status/{rid}", timeout=30).json()
            except (httpx.HTTPError, ValueError):
                return None

        st, statuses, timed_out, timeout_reason = wait_for_run(get_status)
        logs = [str(x) for x in st.get("logs") or []]
        broken: list[str] = []  # Fix #779
        if st.get("is_healthy"):
            rec["root_status"] = root_statuses(st, self.port)
            if failed := failed_services(logs):
                rec["failed_services"] = failed
            broken = [root_verdict.error_line(p, code) for p, known in failing_roots(st, rec["root_status"]).items()
                      if (code := root_verdict.lasting_error(p, known))]
            proof: list[str] = []  # Fix #893: 3xx kokte hedef kodu basarida da log'a yazilir
            for p, known in failing_redirects(st, rec["root_status"]).items():  # Fix #803
                code, line = root_verdict.redirect_check(p, known, published_ports(st, self.port))
                if code:
                    broken.append(root_verdict.error_line(p, code))
                if line:
                    proof.append(line)
            if external := redirect_external(proof):  # Fix #902: yalniz kanit alani; karar (`broken`) degismez
                rec["redirect_external"] = external
            # Fix #894: kok 404 ise uygulamanin kaynakta bildirdigi rota da sorulur; yalniz kanit, karar (`broken`) degismez
            alt, alt_lines = alt_route_evidence(rec.get("path"), rec["root_status"], published_ports(st, self.port))
            if alt:
                rec["alt_route"] = alt
            logs = logs + proof + alt_lines + broken
        if published := published_image_evidence(logs):  # Fix #943: yalniz kanit alani; karar degismez
            rec["published_image"] = published
        try:
            self.c.post(f"/stop/{rid}", timeout=60)
        except httpx.HTTPError:
            pass
        rec["run_s"] = round(time.monotonic() - t0, 1)
        rec["statuses"] = statuses
        rec["final_framework"] = st.get("framework")
        self._save_log(rec, merge_phase_marks(logs, st.get("phase_marks")))  # Fix #918: yalniz dosyaya; siniflandirma ham gunluge bakar
        if st.get("is_healthy") and st.get("framework") != "generic_http" and not broken:
            return {**rec, "verdict": "success", "is_desktop": bool(st.get("is_desktop"))}
        stage = stage_of(statuses, timed_out, logs)
        out = {**rec, "verdict": "fail", "stage": stage, "timed_out": timed_out,
               "class": failure_class(logs, stage, timed_out),
               "log_tail": [ln[:300] for ln in logs[-LOG_TAIL:]]}
        if timed_out and timeout_reason:
            out["timeout_reason"] = timeout_reason  # Fix #211: base | silent | cap
        return out

    def _save_log(self, rec: dict, logs: list[str]) -> None:
        path = LOG_DIR / unique_log_name(rec)  # Fix #919: ayni repo+commit tekrarinda eski gunluk korunur
        rec["log_path"] = str(path)
        path.write_text("\n".join(logs), encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- ana dongu

class Loop:
    def __init__(self, workers: int, sample: Path, results: Path, queue: Path, queue_only: bool = False) -> None:
        self.queue_only = queue_only  # duzeltme evresi: yeni orneklem reposu alinmaz, yalniz kuyruk
        self.workers = workers
        self.disk_low_logged: Optional[float] = None
        self.last_prune: Optional[float] = None
        self.sample = [json.loads(ln) for ln in sample.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.by_name = {r["full_name"].lower(): r for r in self.sample}
        self.results = results
        self.queue = queue
        self.stop_file = results.parent / "STOP"
        self.backend = Backend()
        self.lock = threading.Lock()
        self.failed_clones: list[Path] = []
        self.low_since: Optional[float] = None

    def next_item(self, busy: set[str]) -> Optional[tuple[dict, str]]:
        while (name := pop_queue(self.queue)) is not None:
            item = self.by_name.get(name.lower()) or {"full_name": name, "url": f"https://github.com/{name}"}
            if name.lower() not in busy:
                return item, "rerun"
        if self.queue_only:
            return None
        done = done_keys(self.results) | busy
        for item in self.sample:
            if item["full_name"].lower() not in done:
                return item, "sample"
        return None

    def record(self, rec: dict, others: tuple[str, ...] = ()) -> None:
        with self.lock:
            with self.results.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        path = Path(rec["path"]) if rec.get("path") else None
        if path and rec.get("verdict") in ("fail", "error"):
            self._strip_heavy(path)
            self.failed_clones.append(path)
            while len(self.failed_clones) > KEEP_FAILED_CLONES:
                self._remove(self.failed_clones.pop(0))
        elif path:
            self._remove(path)
        if path and rec.get("run_s"):
            remove_compose_leftovers(path)
            release_docker_space(path.name, others)
        log(f"{rec['repo']}: {rec.get('verdict')} {rec.get('stage') or ''} {rec.get('class') or ''} "
            f"fw={rec.get('framework')} {rec.get('run_s', rec.get('detect_s'))}s")

    def _strip_heavy(self, path: Path) -> None:
        """Saklanan basarisiz klon yalniz kaynak incelemesi icindir: bagimlilik/derleme klasorleri silinir."""
        for heavy in heavy_dirs(path):
            self._remove(heavy)

    def _remove(self, path: Path) -> None:
        try:
            remove_tree(path)
        except OSError as exc:
            log(f"silinemedi {path}: {exc}")

    def gates(self, busy: Optional[set[str]] = None) -> bool:
        """Yeni deneme baslatilabilir mi? Disk azsa klonlar silinir, yine azsa beklenir; bellek azsa beklenir.

        Bellek azken surmekte olan denemeler oldurulmez: yeni deneme baslatilmaz, bitenler beklenir.
        WSL/Docker bellegi gec geri verdigi icin esik altinda uzun sure kalmak normaldir.
        Disk temizligi bellekteki listeye degil diske bakar: dongu yeniden baslayinca liste bos kalir
        ama onceki calismanin klonlari diskte durur (2026-12-17 02:25, bos alan 4 GB'a dustu).
        """
        if free_disk_gb() < MIN_FREE_DISK_GB:
            busy_dirs = {workspace_name(n).lower() for n in (busy or set())}
            stale = sorted((d for d in WORKSPACE.iterdir() if d.is_dir() and d.name.lower() not in busy_dirs),
                           key=lambda d: d.stat().st_mtime) if WORKSPACE.is_dir() else []
            log(f"disk az ({free_disk_gb():.1f} GB): {len(stale)} klon siliniyor")
            self.failed_clones.clear()
            for d in stale:
                self._remove(d)
            critical = free_disk_gb() < CRITICAL_DISK_GB
            if free_disk_gb() < MIN_FREE_DISK_GB and (critical or not busy) and self._may_prune():
                prune_caches(busy=bool(busy))  # kritikte suren deneme olsa da: yalniz kilit paylasmayanlar
                prune_trial_images()
            if free_disk_gb() < MIN_FREE_DISK_GB:
                if self.disk_low_logged is None or time.monotonic() - self.disk_low_logged > 600:
                    log(f"disk hala az ({free_disk_gb():.1f} GB): yeni deneme baslatilmiyor")
                    self.disk_low_logged = time.monotonic()
                return False
        ram = free_ram_gb()
        if ram >= MIN_FREE_RAM_GB:
            self.low_since = None
            return True
        if self.low_since is None:
            self.low_since = time.monotonic()
            log(f"bellek az ({ram:.2f} GB): yeni deneme baslatilmiyor")
        return False

    def _may_prune(self) -> bool:
        now = time.monotonic()
        if self.last_prune is not None and now - self.last_prune < CACHE_PRUNE_EVERY_S:
            return False
        self.last_prune = now
        return True

    def run_forever(self) -> None:
        if free_disk_gb() < ROOMY_DISK_GB:  # hic deneme kosmuyor: paket depolari guvenle silinebilir
            prune_caches()
            self._may_prune()
        self.backend.start()
        client = httpx.Client(base_url=f"http://127.0.0.1:{API_PORT}/api")
        pool = ThreadPoolExecutor(max_workers=self.workers)
        running: dict[Future, tuple[str, int]] = {}
        free_ports = [8301 + i * 7 for i in range(self.workers)]
        while True:
            restart = (git_head() != self.backend.commit or self.backend.served >= RESTART_EVERY
                       or not self.backend.healthy())
            stopping = self.stop_file.exists()
            if (restart or stopping) and running:
                self._collect(wait(running, return_when=FIRST_COMPLETED).done, running, free_ports)
                continue
            if stopping:
                log("STOP dosyasi goruldu; dongu bitiyor")
                break
            if restart:
                log("backend yeniden baslatiliyor")
                self.backend.start()
            if len(running) < self.workers:
                if not self.gates({name for name, _ in running.values()}):
                    if running:
                        # Suresiz beklenmez: bellek/disk acilinca bos isci hemen yeni deneme alir
                        self._collect(wait(running, timeout=30, return_when=FIRST_COMPLETED).done, running, free_ports)
                    else:
                        time.sleep(30)
                    continue
                nxt = self.next_item({name for name, _ in running.values()})
                if nxt is None and not running:
                    log("orneklem bitti")
                    break
                if nxt is not None:
                    item, source = nxt
                    port = free_ports.pop()
                    trial = Trial(client, port, self.backend.commit)
                    running[pool.submit(trial.run, item, source)] = (item["full_name"].lower(), port)
                    self.backend.served += 1
                    continue
            self._collect(wait(running, return_when=FIRST_COMPLETED).done, running, free_ports)
        pool.shutdown(wait=True)
        self.backend.stop()

    def _collect(self, done, running: dict, free_ports: list[int]) -> None:
        for fut in done:
            name, port = running.pop(fut)
            free_ports.append(port)
            try:
                self.record(fut.result(), tuple(n for n, _ in running.values()))
            except Exception as exc:  # noqa: BLE001 - tek repo hatasi donguyu durdurmaz
                log(f"{name}: deneme istisnasi {exc!r}")


def main(argv: Optional[list[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--sample", type=Path, default=DATA / "sample-v1.jsonl")
    ap.add_argument("--results", type=Path, default=DATA / "results.jsonl")
    ap.add_argument("--queue", type=Path, default=DATA / "queue.txt")
    ap.add_argument("--queue-only", action="store_true", help="orneklemden yeni repo alma (duzeltme evresi)")
    a = ap.parse_args(argv)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    loop = Loop(a.workers, a.sample, a.results, a.queue, a.queue_only)
    try:
        loop.run_forever()
    finally:
        loop.backend.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
