"""Fix #294: zorunlu, gizli olmayan yerel host/alan adi env anahtari (`ENV.fetch('APP_HOST')`, varsayilansiz).

Imza (vol1ura/Sat_9am_5km): `config/application.rb:50: key not found: "APP_HOST" (KeyError)`. Anahtar bir host/alan adidir,
sir degildir; yerel calistirmada `localhost` yeterlidir. Kural: Ruby kaynaginda tek argumanli `ENV.fetch('X')` ve X
`APP|SITE|WEB|BASE|PUBLIC|SERVER|DEFAULT` + `HOST|HOSTNAME|DOMAIN` ise ve deponun .env / .env.example / .env.sample
dosyalari o anahtara bos olmayan bir deger vermiyorsa konteynere `X=localhost` verilir. API anahtari, parola, token,
URL/DB host'u (DB_HOST, REDIS_HOST...) kapsam disidir; deger uydurulmaz.
"""
import re
from pathlib import Path

from backend.services.stack_info import iter_repo_files, read_text_any

VALUE = "localhost"
_FETCH = re.compile(r"""\bENV\.fetch\(\s*['"]([A-Z][A-Z0-9_]{2,40})['"]\s*\)""")
_NAME = re.compile(r"^(?:APP|SITE|WEB|BASE|PUBLIC|SERVER|DEFAULT)_(?:HOST|HOSTNAME|DOMAIN)$")
_SKIP = frozenset({"node_modules", ".git", "vendor", "tmp", "log", "coverage", "public"})
_ENV_FILES = (".env", ".env.example", ".env.sample", ".env.template")


def _defined(repo_dir: Path, key: str) -> bool:
    pat = re.compile(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=\s*\S", re.MULTILINE)
    return any(f.is_file() and pat.search(read_text_any(f)) for f in (repo_dir / n for n in _ENV_FILES))


def local_host_env(repo_dir: Path) -> tuple[str, ...]:
    """("APP_HOST=localhost",) gibi tuple; kosul yoksa ()."""
    keys: set[str] = set()
    for f in iter_repo_files(repo_dir, (".rb",), max_files=400, skip_dirs=_SKIP):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:200_000]
        except OSError:
            continue
        keys |= {k for k in _FETCH.findall(text) if _NAME.match(k)}
    return tuple(f"{k}={VALUE}" for k in sorted(keys) if not _defined(repo_dir, k))
