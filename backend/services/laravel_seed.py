"""Fix #684: deponun kendi yazdigi `php artisan db:seed`, goclerden sonra bir kez kosar.

Imza: eusonlito/GPS-Tracker (751ecea): tablolar kuruldu, kok yine 500: `Language\\Action\\Request::rowFirst(): Return value must
be of type Language, null returned`; diller tablosu bostu. Tohum komutu composer.json `deploy` betiklerinde yaziyor.
Kosullar: (1) komut composer betiginde (yoksa README'de) acikca var, yalniz bilinen seceneklerle; (2) surucunun veritabanini bu
kosu yan servis olarak kuruyor; (3) DB_HOST yerel ya da o servisin adi, DB_URL/DATABASE_URL bos. (3) planda ve calisma aninda
(surec ortami + .env) ayri ayri denetlenir, cunku ayar plandan sonra degisebilir. Dusen tohumlama yalniz uyarir.

Fix #744: tohum arka planda kosar, sunucuyu beklettirmez. Imza: RetroAchievements/RAWeb (325707c, 983 sn, `no_health_response`):
`migrate`tan sonra README'deki `db:seed` suruyor (`GamesTableSeeder` 68 sn, son satir `PlayerAchievementsSeeder RUNNING`), ayni
repo 95366e3'te (tohumsuz) 756 sn'de sunucuyu acip 5xx vermisti; bu kayitta `artisan serve` hic baslamadi. Hizli tohum (GPS-Tracker)
saniyeler icinde biter; uzun tohum artik sunucunun acilmasini engellemez, ayni kapsayicida arkada surer.
"""
import json
import re
from pathlib import Path
from typing import Iterable, Optional

from backend.services import sidecars
from backend.services.stack_info import read_text_any

_SEED = re.compile(r"\bartisan\s+db:seed\b([^`&|#\n]*)")
_OPTION = re.compile(r"--force|--ansi|--no-interaction|-n|--class[= ]([\"']?)(\\?\w+(?:\\+\w+)*)\1")
_SKIP_SCRIPT = re.compile(r"test|fresh|reset", re.IGNORECASE)
_DB_PORT = {"mysql": 3306, "mariadb": 3306, "pgsql": 5432}
_LOCAL = ("127.0.0.1", "localhost")


def _commands(repo_dir: Path) -> Iterable[str]:
    try:
        scripts = json.loads(read_text_any(repo_dir / "composer.json")).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        scripts = {}
    for name, body in (scripts.items() if isinstance(scripts, dict) else ()):
        if not _SKIP_SCRIPT.search(name):
            yield from (str(line) for line in (body if isinstance(body, list) else [body]))
    for readme in sorted(repo_dir.glob("README*.md")):
        yield from read_text_any(readme).splitlines()


def stated_command(repo_dir: Path) -> Optional[str]:
    """Depodaki ilk `db:seed` komutu, `--force` ile; taninmayan secenek (or. `--database=`) tasiyan satir alinmaz."""
    for line in _commands(repo_dir):
        m = _SEED.search(line)
        if not m or _OPTION.sub("", m.group(1)).strip():
            continue
        options = [f"--class='{o.group(2)}'" if o.group(2) else o.group(0) for o in _OPTION.finditer(m.group(1))]
        return " ".join(["php artisan db:seed", *([] if "--force" in options else ["--force"]), *options])
    return None


def step(repo_dir: Path, driver: str, env: dict[str, str]) -> Optional[str]:
    """Sunucudan onceki kabuk adimi ya da None. Cift tirnak yok: betik sh -c "..." icine konur."""
    port = _DB_PORT.get(driver)
    own = [s for s in sidecars.infra_services(repo_dir) if port in {int(c) for _, c in s.get("port_pairs") or []}]
    hosts = [*_LOCAL, *(n for s in own for n in (s["name"], *(s.get("aliases") or [])) if re.fullmatch(r"[\w.-]+", n))]
    if not own or env.get("DB_HOST", "").strip() not in ("", *hosts) or env.get("DB_URL") or env.get("DATABASE_URL"):
        return None
    command = stated_command(repo_dir)
    if not command:
        return None
    read = "sed -n 's/^{0}=//p' .env 2>/dev/null | tail -1 | tr -d '\\r\\042\\047 '"
    target = (f"${{DB_HOST:-$({read.format('DB_HOST')})}}@$DB_URL$DATABASE_URL"
              f"$({read.format('DB_URL')})$({read.format('DATABASE_URL')})")
    accepted = "|".join(f"{h}@" for h in ("", *dict.fromkeys(hosts)))
    return (f"(case {target} in ({accepted}) {command} || echo 'UYARI: db:seed basarisiz, sunucu yine de baslatiliyor';; "
            f"(*) echo 'UYARI: veritabani bu kosunun yan servisi degil, db:seed atlandi';; esac &)")  # Fix #744: arka planda
