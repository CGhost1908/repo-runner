"""Fix #647: Django + MySQL, baglanti degerleri ortamdan okunuyor ve `.env.example` YER TUTUCU veriyor -> atilabilir yan servis.

Imza (bitmakerla/estela, 46f1643.log:337-374): `config/settings/base.py` DATABASES `django.db.backends.mysql`; HOST/PORT/NAME/USER/
PASSWORD hepsi `env("DB_...")`; `.env.example` DB_HOST=db, DB_PORT=port, DB_USER=dummy. Compose yok, hicbir yan servis kurulmadi;
`runserver` `ValueError: invalid literal for int() with base 10: 'port'` ile dustu (mysql/base.py:212 `int(settings_dict['PORT'])`).
Kural (hepsi birden): `manage.py` var; compose yok ve baska kural mysql/mariadb kurmuyor; ayar dosyasinda MySQL motoru ve bes
alanin HEPSI ortam okumasi (`env("X")`, `os.getenv("X")`, `os.environ["X"]`, `config("X")`); bes anahtar da `.env` (yoksa sablon)
icinde bildirilmis; sablondaki HOST noktasiz bir ad (yer tutucu: baska makinedeki sunucu degil, yerelde cozulmez) ve PORT bos,
3306 ya da sayi olmayan bir yer tutucu. Gercek bir sunucu adresi (noktali ad, IP, loopback) ya da baska bir sayisal port varsa
bu modul devreye girmez.
Davranis: `mysql:8.0` yan servisi eklenir; baglanti anahtarlari yalniz bu yan servise ait uretilmis kullanici/parola ile 127.0.0.1:3306
olarak verilir (`native_env`, #492 ile ayni yol). Sablondaki deger KULLANILMAZ ve parola gunluge yazilmaz.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import disposable_db
from backend.services.django_pg_sidecar import _block, _is_django, _settings_files

SERVICE_NAME = "mysql"
DEFAULT_DB = "app"
_FIELDS = ("HOST", "PORT", "NAME", "USER", "PASSWORD")
_MYSQL_ENGINE = re.compile(r"""['"]ENGINE['"]\s*:\s*['"][\w.]*(?:mysql|mariadb)[\w.]*['"]""")
_ENV_READ = re.compile(
    r"""^(?:\w+(?:\.\w+)?\(\s*['"](\w+)['"]\s*(?:,[^)]*)?\)|os\.environ\[\s*['"](\w+)['"]\s*\])$""")
_DEAD_HOST = re.compile(r"[A-Za-z][\w-]*")
_LOCAL = frozenset({"localhost"})


def _env_key(block: str, field: str) -> Optional[str]:
    """`'HOST': env("DB_HOST"),` -> 'DB_HOST'; ortamdan okunmayan (sabit, hesaplanan) deger ya da yok -> None."""
    m = re.search(rf"""['"]{field}['"]\s*:\s*(.+?)\s*(?:,\s*(?:#.*)?$|\}}\s*$)""", block, re.MULTILINE)
    found = _ENV_READ.match(m.group(1).strip()) if m else None
    return (found.group(1) or found.group(2)) if found else None


def _keys(repo_dir: Path) -> Optional[dict[str, str]]:
    if not _is_django(repo_dir):
        return None
    for text in _settings_files(repo_dir):
        block = _block(text)
        if not block or not _MYSQL_ENGINE.search(block):
            continue
        keys = {f: _env_key(block, f) for f in _FIELDS}
        return keys if all(keys.values()) else None
    return None


def _placeholders(values: dict[str, str], keys: dict[str, str]) -> bool:
    host, port = values.get(keys["HOST"], ""), values.get(keys["PORT"], "")
    if not _DEAD_HOST.fullmatch(host) or host.lower() in _LOCAL:
        return False
    return port in ("", str(disposable_db.PORT["mysql"])) or not port.isdigit()


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    from backend.services.env_loopback_sidecar import env_values, has_compose
    if not (repo_dir / "manage.py").is_file() or has_compose(repo_dir) or disposable_db.under_other_compose(repo_dir):
        return []
    if disposable_db.has("mysql", existing):
        return []
    try:
        keys = _keys(repo_dir)
    except OSError:
        return []
    values = env_values(repo_dir)
    if keys is None or any(k not in values for k in keys.values()) or not _placeholders(values, keys):
        return []
    name = values[keys["NAME"]]
    name = name if disposable_db._NAME.fullmatch(name) else DEFAULT_DB
    password = disposable_db.generated_password(str(repo_dir.resolve()))
    entry = disposable_db.service("mysql", SERVICE_NAME, disposable_db.GENERATED_USER, password, name)
    if entry is None:
        return []
    entry["app_env"] = {keys["HOST"]: "127.0.0.1", keys["PORT"]: str(disposable_db.PORT["mysql"]), keys["NAME"]: name,
                        keys["USER"]: disposable_db.GENERATED_USER, keys["PASSWORD"]: password}
    entry["native_env"] = True
    return [entry]
