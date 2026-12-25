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


def suspects(outcomes: Iterable[tuple], last_status: Callable[[str], Optional[int]]) -> list[tuple]:
    """`outcomes`: (servis, saglikli, surec anahtari). Sagliksiz, arka uc olmayan ve son yaniti 5xx olanlar: (servis, kod)."""
    seen = [(svc, last_status(key)) for svc, healthy, key in outcomes if not healthy and svc.role != "backend"]
    return [(svc, status) for svc, status in seen if status is not None and status >= 500]


def error_line(port: int, status: int) -> str:
    return (f"[ERROR] Sunucu :{port} portunda ayakta ama isteklere HTTP {status} dönüyor; öteki servisler açık olsa da web sayfası "
            f"çalışmadığından koşu başarı sayılmaz (Fix #779). / The server is up on :{port} but answers HTTP {status}: "
            "application error.")
