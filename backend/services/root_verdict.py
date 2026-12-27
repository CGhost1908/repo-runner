"""Fix #779: arayuz/web servisinin koku kalici 5xx ise kosu basari sayilmaz.

Kanit (Deali-Axy/StarBlog cd4ffcc): API :8308 404 (acik), web :8309 her istege 500; "herhangi bir servis saglikli" olcutu kosuyu
basari yapti. Breeze/temphire.angular 47a9ef5 ayni bicimde: arka uc 302, Angular sunucusu 503.
Kural yalniz sikilastirir: saglik denetimi (ve #683/#684 sabirli istegi) bittiginde son yaniti 5xx olan, rolu arka uc olmayan servis
RECHECKS kez yeniden sorulur. Isinip acilan sayfa ve kokunden bilerek JSON 5xx donen API kosuyu dusurmez. Hic yanit vermeyen
servis (HTTP konusmayan isci) bu kuralin konusu degildir; arka uc rolu Fix #323'undur.
"""
import time
from typing import Callable, Iterable, Optional

import httpx

RECHECKS = 3
RECHECK_S = 5.0
ASK_TIMEOUT_S = 20.0
_BASES = ("http://127.0.0.1", "http://localhost", "https://127.0.0.1", "https://localhost")


def ask(port: int) -> Optional[tuple[int, str]]:
    """Yerel kokun (HTTP kodu, icerik turu) yaniti; yanit yoksa None. Tarayici gibi HTML ister."""
    for base in _BASES:
        try:
            # Yalniz yerel adres: kendinden imzali sertifika dogrulanmaz
            res = httpx.get(f"{base}:{port}/", timeout=ASK_TIMEOUT_S, verify=False, headers={"Accept": "text/html,*/*;q=0.8"})
        except httpx.ReadTimeout:
            return None  # baglanti acik, yanit yok: oteki adres ayni sunucudur
        except httpx.HTTPError:
            continue
        return res.status_code, res.headers.get("content-type", "").split(";")[0].strip().lower()
    return None


def local_scheme(port: int) -> str:
    """Fix #895: kullaniciya verilen adresin semasi. Sunucu yalniz TLS konusuyorsa (http baglantisi kopar ya da Go gibi 400
    "HTTP request to an HTTPS server" doner; snowmerak/dbsc-go, davefx/clipboardwire) `https`, yoksa `http`."""
    for scheme in ("http", "https"):
        try:
            res = httpx.get(f"{scheme}://localhost:{port}/", timeout=httpx.Timeout(ASK_TIMEOUT_S, connect=0.5), verify=False)
        except httpx.ReadTimeout:
            return scheme
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return "http"  # port kapali ya da TLS de yok
        except httpx.HTTPError:
            continue
        if scheme == "https" or res.status_code != 400:
            return scheme
    return "http"


def lasting_error(port: int, known: int) -> Optional[int]:
    """Kok hala 5xx mi (kod), yoksa None. `known`: son gorulen 5xx; yeniden sorguda yanit gelmezse o gecerli kalir."""
    status = known
    for attempt in range(RECHECKS):
        if attempt:
            time.sleep(RECHECK_S)
        answer = ask(port)
        if answer is None:
            continue
        status, kind = answer
        if status < 500 or kind.endswith("json"):
            return None
    return status


REDIRECT_HOPS = 5
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]", "0.0.0.0"}


def _port_of(url: str) -> Optional[int]:
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    return parts.port or {"http": 80, "https": 443}.get(parts.scheme)


def follow(port: int, allowed: Optional[set] = None, trace: Optional[dict] = None) -> Optional[tuple[int, str]]:
    """Fix #803: kokten baslayip YEREL yonlendirmeleri (en cok REDIRECT_HOPS sicrama) izler; (son HTTP kodu, icerik turu).
    Yanit yoksa, yonlendirme baska bir konaga (giris saglayicisi vb.) gidiyorsa ya da dongu varsa None: karar verilemez.
    Fix #893: `allowed` verilirse yerel hedef de yalniz o (yayimladigimiz) portlardan biriyse sorulur; degilse sorulmaz (None).
    `trace` verilirse son hedef yazilir: path, code (sorulduysa), skipped (sorulmadiysa True)."""
    from urllib.parse import urljoin, urlsplit

    for base in _BASES:
        url = f"{base}:{port}/"
        try:
            for _ in range(REDIRECT_HOPS + 1):
                res = httpx.get(url, timeout=ASK_TIMEOUT_S, verify=False, follow_redirects=False,
                                headers={"Accept": "text/html,*/*;q=0.8"})
                if not 300 <= res.status_code < 400 or not res.headers.get("location"):
                    if trace is not None:
                        trace.update(path=urlsplit(url).path or "/", code=res.status_code, skipped=False)
                    return res.status_code, res.headers.get("content-type", "").split(";")[0].strip().lower()
                url = urljoin(url, res.headers["location"])
                host_ok = (urlsplit(url).hostname or "") in _LOCAL_HOSTS
                if not host_ok or (allowed is not None and _port_of(url) not in allowed):
                    if trace is not None:  # dis konak ya da yayimlanmamis port: istek ATILMAZ
                        trace.update(path=url, code=None, skipped=True)
                    break
            else:
                return None
            # Fix #903: `127.0.0.1` adini tanimayan uygulama (lylo/pagecord) baska adrese yollar; kullanicinin acacagi
            # `localhost` da sorulur. Ikisi de disari yolluyorsa sonuc eskisi gibi None'dir.
            continue
        except httpx.ReadTimeout:
            return None
        except httpx.HTTPError:
            continue
    return None


def redirect_check(port: int, known: int, allowed: Optional[set] = None) -> tuple[Optional[int], Optional[str]]:
    """Fix #893: (5xx kod ya da None, `[HEALTH] redirect ...` kaniti ya da None). Karar `redirect_error` ile ayni; ek olarak
    yonlendirmenin vardigi hedefin kodu (ya da neden sorulmadigi) log satiri olarak doner."""
    def ask_once():
        trace: dict = {}
        return follow(port, allowed, trace), trace
    return _judge(known, ask_once)


def _judge(known: int, ask_once: Callable) -> tuple[Optional[int], Optional[str]]:
    if not 300 <= known < 400:
        return None, None
    status, line = None, None
    for attempt in range(RECHECKS):
        if attempt:
            time.sleep(RECHECK_S)
        answer, trace = ask_once()
        if trace.get("skipped"):
            return None, f"[HEALTH] redirect {known} -> {trace['path']} -> hedef dış/yayımlanmamış port, sorulmadı"
        if trace.get("code") is not None:
            line = f"[HEALTH] redirect {known} -> {trace['path']} -> {trace['code']}"
        if answer is None:
            continue
        status, kind = answer
        if status < 500 or kind.endswith("json"):
            return None, line
    return (status if status is not None and status >= 500 else None), line


def redirect_error(port: int, known: int) -> Optional[int]:
    """Fix #803: kok 3xx ise yonlendirmenin vardigi sayfa hala 5xx mi (kod), yoksa None. Yalniz SIKILASTIRIR: kok 3xx degilse,
    yonlendirme yerel degilse, varilan sayfa acilirsa (2xx-4xx) ya da JSON 5xx ise (bilerek hata veren API) karar degismez.
    Kanit: early-years-foundation-recovery cbbe641 `/` 302 -> `/maintenance` -> 500; saglik denetimi 302'yi ayakta saymisti."""
    return _judge(known, lambda: (follow(port), {}))[0]


def suspects(outcomes: Iterable[tuple], last_status: Callable[[str], Optional[int]]) -> list[tuple]:
    """`outcomes`: (servis, saglikli, surec anahtari). Sagliksiz, arka uc olmayan ve son yaniti 5xx olanlar: (servis, kod)."""
    seen = [(svc, last_status(key)) for svc, healthy, key in outcomes if not healthy and svc.role != "backend"]
    return [(svc, status) for svc, status in seen if status is not None and status >= 500]


def error_line(port: int, status: int) -> str:
    return (f"[ERROR] Sunucu :{port} portunda ayakta ama isteklere HTTP {status} dönüyor; öteki servisler açık olsa da web sayfası "
            f"çalışmadığından koşu başarı sayılmaz (Fix #779). / The server is up on :{port} but answers HTTP {status}: "
            "application error.")
