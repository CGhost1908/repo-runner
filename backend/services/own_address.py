"""Fix #613: uygulama KENDI disaridan gorunen adresini (`BASE_URL`, `PUBLIC_URL` ...) isteyip cikiyorsa kosunun gercek yerel
adresi verilir. Deger uydurma degildir: uygulama tam olarak `http://localhost:<port>` adresinde acilir.

Kanit: iloveitaly/python-starter-template `EnvNotSetError: Environment variable "BASE_URL" not set`; rim-platform/rim-server
`set RIM_KEY_LOGIN_AUDIENCES or RIM_PUBLIC_BASE_URL to the host[:port] clients reach this server at`.
Kural: ad ya tam olarak bilinen bir "kendi adresim" adidir ya da on eki deponun adindan bir sozcuktur (`RIM_`). Baska hizmetin
adresi olabilecek adlar (`API_BASE_URL`, `OPENAI_BASE_URL`, `KEYCLOAK_PUBLIC_URL`) alinmaz. Depoda yazan deger her zaman kazanir.
"""
import re
from pathlib import Path
from typing import Iterable, Optional

_OWN = frozenset({"BASE_URL", "PUBLIC_URL", "PUBLIC_BASE_URL", "SITE_URL", "APP_URL", "APP_BASE_URL", "SITE_BASE_URL",
                  "EXTERNAL_URL", "PUBLIC_SITE_URL", "PUBLIC_APP_URL", "APP_PUBLIC_URL"})


_OWN_DOMAIN = re.compile(r"(?:^|_)DOMAIN$")
_LOCAL_HOST_PORT = re.compile(r"(localhost|127\.0\.0\.1):(\d{2,5})")
# RFC 2606: yalniz belge icin ayrilmis adlar; hicbir zaman gercek bir sunucu degildir
_PLACEHOLDER_URL = re.compile(r"https?://(?:[\w-]+\.)*(?:example\.(?:com|net|org)|example)(?::\d+)?/?", re.IGNORECASE)
_ENV_FILES = (".env", ".env.example", ".env.sample", ".env.template")


def moved_domains(dirs: Iterable[Path], port: Optional[int], given: Iterable[str] = ()) -> dict[str, str]:
    """Fix #890: depo kendi alan adini `APEX_DOMAIN=localhost:8080` diye yaziyor, kosu baska portta aciliyor ->
    `localhost:<port>`. code4romania/redirectioneaza Host basligini bununla karsilastirip her sayfaya 404 veriyordu.
    Fix #900: kendi adresi `APP_URL=http://panel.example.com` gibi yer tutucuysa kosunun adresi (reviactyl/panel kullaniciyi
    var olmayan o siteye yonlendiriyordu)."""
    from backend.services.sidecars import read_dotenv
    found: dict[str, str] = {}
    for folder in dirs:
        for name in _ENV_FILES:
            found = {**read_dotenv(folder / name), **found}
    own = {k: _LOCAL_HOST_PORT.fullmatch(v) for k, v in found.items() if _OWN_DOMAIN.search(k) and k not in set(given)}
    placeholders = [k for k, v in found.items() if _PLACEHOLDER_URL.fullmatch(v) and k not in set(given)]
    return {**{k: f"{m[1]}:{port}" for k, m in own.items() if m and port and int(m[2]) != port},
            **values(placeholders, Path(), port)}


def values(names: Iterable[str], repo_dir: Path, port: Optional[int]) -> dict[str, str]:
    """{ad: http://localhost:port} yalniz kendi adresi olan adlar icin; port bilinmiyorsa {}."""
    if not port:
        return {}
    words = {w.upper() for w in re.split(r"[^A-Za-z0-9]+", repo_dir.name) if len(w) > 2} - {"API", "BACKEND", "SERVER", "WEB"}
    return {n: f"http://localhost:{port}" for n in names
            if n in _OWN or (n.partition("_")[0] in words and n.partition("_")[2] in _OWN)}
