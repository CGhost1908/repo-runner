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


def values(names: Iterable[str], repo_dir: Path, port: Optional[int]) -> dict[str, str]:
    """{ad: http://localhost:port} yalniz kendi adresi olan adlar icin; port bilinmiyorsa {}."""
    if not port:
        return {}
    words = {w.upper() for w in re.split(r"[^A-Za-z0-9]+", repo_dir.name) if len(w) > 2} - {"API", "BACKEND", "SERVER", "WEB"}
    return {n: f"http://localhost:{port}" for n in names
            if n in _OWN or (n.partition("_")[0] in words and n.partition("_")[2] in _OWN)}
