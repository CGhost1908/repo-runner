"""Fix #290 (+#315 PostgreSQL yan servisi): Django `runserver` ayakta ama SQLite semasi yok -> `migrate --noinput` bir kez, sonra ayni komutla yeniden deneme.

Imza (juntagrico/juntagrico): gunlukte `You have N unapplied migration(s)` (runserver acilisinda) VE her istekte
`sqlite3.OperationalError: no such table: <t>` (HTTP 500). Tablo yoksa sunucu hicbir sayfayi sunamaz; urun `migrate`
adimini hic calistirmiyordu (yalniz Laravel/Rails icin vardi).

Guvenlik / kapsam: imza SQLite'a ozgudur (yerel, atilabilir dosya veritabani); PostgreSQL/MySQL hatalari bu imzayi
uretmez, o projelerde hicbir sey degismez. Komut `<manage.py> migrate --noinput` (venv python, repo kokunde, 300 sn
tavan); kimlik dogrulama, ayarlar ve ortam degiskenleri degistirilmez, superuser olusturulmaz. Ust sinir 1 deneme
(`run[RETRY_KEY]`); migrate basarisiz olursa yeniden baslatilmaz.
"""
import re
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
_BOXED_RUNSERVER = re.compile(r"(?<![^\s\"'(;&])((?:\w+=[^\s\"']+\s+)*python3?\s+[^\s\"';&]*manage\.py)\s+runserver\b")


def container_plan(run: dict, lines, run_command: Optional[str]) -> Optional[str]:
    """Ayni `docker run` komutu, sunucudan once `migrate --noinput` ile (ve `run[RETRY_KEY]` isaretlenir) ya da None."""
    cmd = run_command or ""
    if run.get(RETRY_KEY) or not cmd.startswith("docker run ") or " sh -c " not in cmd or re.search(r"manage\.py\s+migrate\b", cmd):
        return None
    if len(_BOXED_RUNSERVER.findall(cmd)) != 1 or not signature(lines, need_unapplied=False):
        return None
    run[RETRY_KEY] = "container"
    return _BOXED_RUNSERVER.sub(lambda m: f"{m.group(1)} migrate --noinput && {m.group(0)}", cmd)


def plan(run: dict, lines, run_command: Optional[str]) -> Optional[str]:
    """Calistirilacak migrate komutu (ve `run[RETRY_KEY]` isaretlenir) ya da None."""
    if run.get(RETRY_KEY):
        return None
    cmd = migrate_command(run_command)
    if cmd is None or not signature(lines):
        return None
    run[RETRY_KEY] = cmd
    return cmd
