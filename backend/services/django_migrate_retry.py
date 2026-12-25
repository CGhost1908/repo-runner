"""Fix #290 (+#315 PostgreSQL yan servisi): Django `runserver` ayakta ama SQLite semasi yok -> `migrate --noinput` bir kez, sonra ayni komutla yeniden deneme.

Imza (juntagrico/juntagrico): gunlukte `You have N unapplied migration(s)` (runserver acilisinda) VE her istekte
`sqlite3.OperationalError: no such table: <t>` (HTTP 500). Tablo yoksa sunucu hicbir sayfayi sunamaz; urun `migrate`
adimini hic calistirmiyordu (yalniz Laravel/Rails icin vardi).

Guvenlik / kapsam: imza SQLite'a ozgudur (yerel, atilabilir dosya veritabani); PostgreSQL/MySQL hatalari bu imzayi
uretmez, o projelerde hicbir sey degismez. Komut `<manage.py> migrate --noinput` (venv python, repo kokunde, 300 sn
tavan); kimlik dogrulama, ayarlar ve ortam degiskenleri degistirilmez, superuser olusturulmaz. Ust sinir 1 deneme
(`run[RETRY_KEY]`); migrate basarisiz olursa yeniden baslatilmaz.
"""
import json
import re
import shlex
from typing import Optional

RETRY_KEY = "django_migrate_retry"
_UNAPPLIED = re.compile(r"You have \d+ unapplied migration")
_NO_TABLE = re.compile(r"(?:sqlite3|django\.db\.utils)\.OperationalError: no such table:")
# Fix #315: ayni imza Runner'in kurdugu atilabilir PostgreSQL yan servisinde (openstax/openstax-cms: `relation "wagtailcore_site"
# does not exist`, 824 unapplied migration). Yalniz gunlukte `[SIDECAR] <ad> (<postgres/postgis/pgvector imaji>) started` varsa
# gecerlidir; yan servis yoksa (gercek/dis veritabani) PostgreSQL hatasi eskisi gibi migrate tetiklemez.
_PG_NO_TABLE = re.compile(r'(?:psycopg2?\.errors\.UndefinedTable|django\.db\.utils\.ProgrammingError): relation "[^"]+" does not exist')
_PG_SIDECAR = re.compile(r"\[SIDECAR\] \S+ \([^)]*(?:postgres|postgis|pgvector)[^)]*\) started")
_RUNSERVER = re.compile(r"^\s*(?:python3?|py)\s+(\S*manage\.py)\s+runserver\b")


def migrate_command(run_command: Optional[str]) -> Optional[str]:
    """`python <manage.py> runserver ...` -> `python <manage.py> migrate --noinput`; baska komutta None."""
    m = _RUNSERVER.match(run_command or "")
    return f"python {m.group(1)} migrate --noinput" if m else None


def signature(lines, need_unapplied: bool = True) -> bool:
    text = [str(l) for l in lines]
    if need_unapplied and not any(_UNAPPLIED.search(t) for t in text):
        return False
    if any(_NO_TABLE.search(t) for t in text):
        return True
    return any(_PG_SIDECAR.search(t) for t in text) and any(_PG_NO_TABLE.search(t) for t in text)


# Fix #609 (pretalx/pretalx): Windows'ta kurulamayan Django kapsayicida calisiyor; komut `docker run ... sh -c "... python
# src/manage.py runserver ..."` oldugu icin #290 uymuyordu. Kapsayicida stdout tamponlu: `unapplied` satiri gunluge dusmeyebilir.
# Fix #781: `python -m <paket> runserver` de ayni komut (pretalx belgesi `python -m pretalx`).
_BOXED_RUNSERVER = re.compile(
    r"(?<![^\s\"'(;&])((?:\w+=[^\s\"']+\s+)*python3?\s+(?:[^\s\"';&]*manage\.py|-m\s+[A-Za-z_][\w.]*))\s+runserver\b")


def container_plan(run: dict, lines, run_command: Optional[str]) -> Optional[str]:
    """Ayni `docker run` komutu, sunucudan once `migrate --noinput` ile (ve `run[RETRY_KEY]` isaretlenir) ya da None."""
    cmd = run_command or ""
    if run.get(RETRY_KEY) or not cmd.startswith("docker run ") or " sh -c " not in cmd or re.search(r"(?:manage\.py|-m\s+[\w.]+)\s+migrate\b", cmd):
        return None
    if len(_BOXED_RUNSERVER.findall(cmd)) != 1 or not signature(lines, need_unapplied=False):
        return None
    run[RETRY_KEY] = "container"
    return _BOXED_RUNSERVER.sub(lambda m: f"{m.group(1)} migrate --noinput && {m.group(0)}", cmd)


# Fix #687 (pretalx/pretalx c0d6ac7): #609 kapsayiciyi silip `pip install .`i (1900 sn) bastan kosturuyordu; ikinci kosu goce hic
# varamadi. Goc ayaktaki kapsayicinin icinde (`docker exec`) kosar; Django yeniden baslamadan yeni semayi gorur.
EXEC_MIGRATE_S = 900.0  # baglama noktasindaki SQLite'a yazmak yavas
_CD = re.compile(r"(?:^|[;&]\s*)cd\s+([\w./-]+)\s*&&")


def boxed_manage(run_command: Optional[str]) -> Optional[str]:
    """Kapsayici betigindeki `[cd X &&] [A=1] python <manage.py>`; calisma klasoru belirsizse None."""
    script = (run_command or "").partition(" sh -c ")[2].strip().strip('"')
    found = list(_BOXED_RUNSERVER.finditer(script))
    if len(found) != 1:
        return None
    before = script[:found[0].start()]
    folders = _CD.findall(before)
    if len(re.findall(r"\bcd\s", before)) != len(folders) or len(folders) > 1:
        return None
    return "".join(f"cd {d} && " for d in folders) + found[0].group(1)


def is_own_boxed_database(target: dict, sidecar_names) -> bool:
    """Kapsayici icinden okunan hedef bu kosunun mu: SQLite (depo kopyasi) ya da pod'daki yan servis (`sidecar_names`)."""
    if str(target.get("engine")).endswith(("sqlite3", "spatialite")):
        return True
    names = set(sidecar_names)
    host = "127.0.0.1" if target.get("host") in names else target.get("host")
    default = next((p for name, p in _ENGINE_PORTS if name in str(target.get("engine"))), "")
    return bool(names) and is_own_database({**target, "host": host, "port": target.get("port") or default},
                                           {p: p for _, p in _ENGINE_PORTS})


def plan(run: dict, lines, run_command: Optional[str]) -> Optional[str]:
    """Calistirilacak migrate komutu (ve `run[RETRY_KEY]` isaretlenir) ya da None."""
    if run.get(RETRY_KEY):
        return None
    cmd = migrate_command(run_command)
    if cmd is None or not signature(lines):
        return None
    run[RETRY_KEY] = cmd
    return cmd


# Fix #680 (TruePPM/trueppm): kok 404 donuyor, 500 imzasi hic olusmuyor; arayuz acik ama her API cagrisi tablosuz. 500 beklenmez,
# buna karsilik hedef veritabani Django'nun KENDI ayarindan okunur ve bu kosunun pod'u oldugu kanitlanmadan goc calismaz.
TARGET_MARK = "RR_DB_TARGET="
# Tek satir ve cift tirnaksiz: `manage.py shell -c <kod>`. Parola/kullanici adi yazilmaz.
TARGET_PROBE = (
    "import json; from django.conf import settings; d = settings.DATABASES.get('default', {}); "
    f"print('{TARGET_MARK}' + json.dumps({{'engine': str(d.get('ENGINE', '')), 'host': str(d.get('HOST') or ''), "
    "'port': str(d.get('PORT') or ''), 'redirected': any(k in (d.get('OPTIONS') or {}) for k in "
    "('host', 'hostaddr', 'port', 'service', 'dsn', 'unix_socket', 'read_default_file'))}))")
# Fix #781 (pretalx/pretalx c4f9936): depo `shell` komutunu ezmis, `--event` verilmeden -1 ile cikiyor; hedef hic okunamiyordu.
# manage.py/paket kendi ayar secimiyle calisir ama komut yerine yalniz TARGET_PROBE kosar: hicbir yonetim komutu calismaz.
_SETTINGS_PROBE = f"""import os, runpy, sys
from django.core import management
def show(*args, **options):
    {TARGET_PROBE}
management.execute_from_command_line = show
form = sys.argv[1:]
sys.argv = [form[-1], 'help']
if form[0] == '-m':
    sys.path.insert(0, os.getcwd())
    runpy.run_module(form[1], run_name='__main__')
else:
    sys.path.insert(0, os.path.dirname(os.path.abspath(form[0])))
    runpy.run_path(form[0], run_name='__main__')
"""


def settings_probe(manage: str) -> str:
    """`[cd X &&] [A=1] python <manage.py | -m paket>` -> ayni on ekle, `shell` komutu gerektirmeyen hedef sorgusu."""
    head, python, form = re.fullmatch(r"(.*?)(python3?)\s+(\S*manage\.py|-m\s+[\w.]+)", manage).groups()
    return f"{head}{python} -c {shlex.quote(_SETTINGS_PROBE)} {form}"


_ENGINE_PORTS = (("postg", 5432), ("mysql", 3306))
_LOCAL = frozenset({"localhost", "127.0.0.1", "::1"})


def quiet_plan(run: dict, lines, run_command: Optional[str]) -> Optional[str]:
    """Saglikli sunucunun gunlugunde `unapplied migration` varsa migrate komutu (bir kez) ya da None."""
    cmd = migrate_command(run_command)
    if run.get(RETRY_KEY) or cmd is None or not any(_UNAPPLIED.search(str(l)) for l in lines):
        return None
    run[RETRY_KEY] = cmd
    return cmd


def parse_target(output: str) -> Optional[dict]:
    """TARGET_PROBE ciktisindaki veritabani hedefi; okunamadiysa None."""
    line = next((l for l in output.splitlines() if l.startswith(TARGET_MARK)), None)
    try:
        found = json.loads(line[len(TARGET_MARK):]) if line else None
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def is_own_database(target: Optional[dict], published: dict[int, int]) -> bool:
    """Hedef, pod'un docker'in bildirdigi ana makine portu mu? Adres ya da port belirsizse False."""
    if not target or target.get("redirected") or target.get("host") not in _LOCAL:
        return False
    port = next((p for name, p in _ENGINE_PORTS if name in str(target.get("engine"))), None)
    return port in published and str(published[port]) == str(target.get("port"))
