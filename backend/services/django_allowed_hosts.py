"""Fix #618: ortam degiskeninden okunan ALLOWED_HOSTS yerel adresi icermiyorsa, yalniz bu kosuya `localhost,127.0.0.1` eklenir.

Kanit (bitmakerla/estela): `ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS").split(",")`, .env.example `DJANGO_ALLOWED_HOSTS=` -> [""];
gunluk `"GET / HTTP/1.1" 400 143`. 143 bayt, Django'nun varsayilan "Bad Request (400)" sayfasinin tam uzunlugudur
(DisallowedHost); DEBUG=False iken konsola baska satir yazilmaz.
Kural: yalniz `manage.py runserver`; ayar dosyasi degiskeni VIRGULLU liste olarak okuyor ve ad .env/sablonda yaziyor. `*` ya da
yerel ad varsa, liste bicimi baskaysa dokunulmaz. Dosya degismez; ortamda acikca verilen deger kazanir.
"""
import os
import re
from pathlib import Path

from backend.services.env_template_names import ENV_TEMPLATE_FILES
from backend.services.stack_info import REPO_SKIP_DIRS

LOCAL = ("localhost", "127.0.0.1")
_VAR = r"[\"'](?P<name>[A-Z][A-Z0-9_]*)[\"']"
_SPLIT = re.compile(rf"^ALLOWED_HOSTS\s*=\s*[\w.]+(?:\(|\[)\s*{_VAR}[^\n]*[)\]]\.split\(\s*[\"'],[\"']\s*\)", re.MULTILINE)
_LIST = re.compile(rf"^ALLOWED_HOSTS\s*=\s*\w+\.list\(\s*{_VAR}", re.MULTILINE)
_HOSTS = re.compile(r"[\w.\-\[\]:*]+(?:\s*,\s*[\w.\-\[\]:*]+)*")
MAX_FILES, MAX_BYTES, MAX_DEPTH = 200, 400_000, 4


def _settings(svc_dir: Path) -> list[Path]:
    """`settings.py` ve `settings/*.py`; .venv, node_modules gibi klasorlere hic girilmez."""
    out: list[Path] = []
    for folder, dirs, files in os.walk(svc_dir):
        here = Path(folder)
        deep = len(here.relative_to(svc_dir).parts) >= MAX_DEPTH
        dirs[:] = [] if deep else sorted(d for d in dirs if d not in REPO_SKIP_DIRS and not d.startswith("."))
        out += [here / n for n in sorted(files) if n.endswith(".py") and (n.startswith("settings") or here.name == "settings")]
    return out[:MAX_FILES]


def _names(svc_dir: Path) -> set[str]:
    found: set[str] = set()
    for path in _settings(svc_dir):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore") if path.stat().st_size <= MAX_BYTES else ""
        except OSError:
            continue
        found |= {m.group("name") for pattern in (_SPLIT, _LIST) for m in pattern.finditer(text)}
    return found


def values(cmd: list[str], svc_dir: Path, repo_dir: Path) -> dict[str, str]:
    """{degisken: yerel adlari da iceren liste}; gerek yoksa {}."""
    if "runserver" not in cmd or not any(t.endswith("manage.py") for t in cmd):
        return {}
    from backend.services import sidecars
    declared: dict[str, str] = {}
    for folder in dict.fromkeys((repo_dir, svc_dir)):
        for name in (*reversed(ENV_TEMPLATE_FILES), ".env"):
            if (folder / name).is_file():
                declared.update(sidecars.read_dotenv(folder / name))
    out = {}
    for name in _names(svc_dir) & declared.keys():
        value = declared[name].strip()
        hosts = [h.strip() for h in value.split(",") if h.strip()]
        if value and not _HOSTS.fullmatch(value) or "*" in hosts or set(LOCAL) & set(hosts):
            continue
        out[name] = ",".join([*hosts, *LOCAL])
    return out
