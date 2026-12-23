"""Fix #290: Django `runserver` ayakta ama SQLite semasi yok -> `migrate --noinput` bir kez, sonra ayni komutla yeniden deneme.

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
_RUNSERVER = re.compile(r"^\s*(?:python3?|py)\s+(\S*manage\.py)\s+runserver\b")


def migrate_command(run_command: Optional[str]) -> Optional[str]:
    """`python <manage.py> runserver ...` -> `python <manage.py> migrate --noinput`; baska komutta None."""
    m = _RUNSERVER.match(run_command or "")
    return f"python {m.group(1)} migrate --noinput" if m else None


def signature(lines) -> bool:
    text = [str(l) for l in lines]
    return any(_UNAPPLIED.search(t) for t in text) and any(_NO_TABLE.search(t) for t in text)


def plan(run: dict, lines, run_command: Optional[str]) -> Optional[str]:
    """Calistirilacak migrate komutu (ve `run[RETRY_KEY]` isaretlenir) ya da None."""
    if run.get(RETRY_KEY):
        return None
    cmd = migrate_command(run_command)
    if cmd is None or not signature(lines):
        return None
    run[RETRY_KEY] = cmd
    return cmd
