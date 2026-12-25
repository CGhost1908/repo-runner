"""Fix #770: sqlx goclerini kendisi calistirmayan Rust uygulamasinin semasi, bu kosunun PostgreSQL yan servisinde tamamlanir.

Kanit (ardinbig/storm-api 555d809): README `sqlx migrate run --source migrations`; sunucu goc calistirmiyor. Compose yedi gocun
yalniz ilk dordunu init dosyasi olarak bagliyor, 005'in ekledigi `role` sutunu olmayinca yonetici hesabi kurulamadi.
Kural: Cargo.toml'da sqlx var, `migrations/` tamamen sqlx duzeninde (`<sayi>_<ad>.sql`), test disi hicbir kaynak goc klasorune
ya da `migrate!`/`Migrator`a deginmiyor ve kosuda tek PostgreSQL yan servisi var. sqlx-cli derlenmez; dosyalar yan servisin
icindeki psql ile, sqlx'in yaptigi gibi sirayla ve her biri kendi isleminde uygulanir.
`_sqlx_migrations` kayitlari sqlx'in bicimiyle (SHA-384 saglama) yazilir: uygulama ya da kullanici sonradan `migrate run` derse
cakismaz. Compose'un init dosyasi olarak uyguladiklari yeniden kosmaz, yalniz kaydedilir.
Guvenlik: `docker exec` yalniz bu kosunun kendi kapsayicisinda calisir; uygulamanin DATABASE_URL'i hic kullanilmaz.
"""
import hashlib
import re
import subprocess
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from backend.services import seaorm_migrate, sidecars

_DEPENDS = re.compile(r"^\s*sqlx\s*[=.]|^\s*\[[\w.-]*dependencies\.sqlx\]", re.MULTILINE)
_OWN = re.compile(r"^(?!\s*//).*(?:\bmigrate!|\bMigrator\b|[\"'/\\]migrations\b)", re.MULTILINE)  # yorum satiri sayilmaz
_FILE = re.compile(r"(\d+)_(.+?)(?:\.up)?\.sql")
_OTHER_TOOL = re.compile(rb"^--\s*(?:migrate:up|\+goose|\+migrate)", re.MULTILINE)
_INIT_DIR = "/docker-entrypoint-initdb.d/"
_BOM = b"\xef\xbb\xbf"
TIMEOUT_S = 180
_PSQL = ('PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -q -At -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" '
         '-d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}"')
_TABLE = ("CREATE TABLE IF NOT EXISTS _sqlx_migrations (version BIGINT PRIMARY KEY, description TEXT NOT NULL, "
          "installed_on TIMESTAMPTZ NOT NULL DEFAULT now(), success BOOLEAN NOT NULL, checksum BYTEA NOT NULL, "
          "execution_time BIGINT NOT NULL);\n")
_MARK = "RR_APPLIED"


class Migration(NamedTuple):
    version: int
    description: str
    path: Path
    sql: bytes


def _read(folder: Path) -> Optional[list[Migration]]:
    """Klasordeki ileri gocler sirayla; sqlx duzeninde olmayan bir .sql varsa None."""
    out = []
    for path in sorted(folder.glob("*.sql")):
        m = _FILE.fullmatch(path.name)
        if m is None:
            return None
        if path.name.endswith(".down.sql"):
            continue
        sql = path.read_bytes()
        if _OTHER_TOOL.search(sql):
            return None
        out.append(Migration(int(m.group(1)), m.group(2).replace("_", " "), path.resolve(), sql))
    return sorted(out) if len({m.version for m in out}) == len(out) else None


def migrations(svc_dir: Path, repo_dir: Path) -> list[Migration]:
    """Disaridan calistirilmasi gereken sqlx gocleri; uygulama kendisi calistiriyorsa ya da duzen farkliysa bos."""
    dirs = list(dict.fromkeys((svc_dir, repo_dir)))
    if not (svc_dir / "Cargo.toml").is_file() or not any(_DEPENDS.search(seaorm_migrate._text(d / "Cargo.toml")) for d in dirs):
        return []
    folder = next((d / "migrations" for d in dirs if any((d / "migrations").glob("*.sql"))), None)
    if folder is None or any((d / "sqlx.toml").is_file() for d in dirs):
        return []
    try:
        found = _read(folder)
    except OSError:
        return []
    return [] if not found or seaorm_migrate._migrates_itself(repo_dir, folder, _OWN) else found


def _record(m: Migration) -> str:
    text = m.description.replace("'", "''")
    return ("INSERT INTO _sqlx_migrations (version, description, success, checksum, execution_time) "
            f"VALUES ({m.version}, '{text}', TRUE, decode('{hashlib.sha384(m.sql).hexdigest()}', 'hex'), 0) ON CONFLICT DO NOTHING;\n")


def script(pending: list[Migration], done: list[Migration]) -> bytes:
    parts = [_TABLE.encode(), *(_record(m).encode() for m in done)]
    for m in pending:
        begin, commit = (b"", b"") if m.sql.startswith(b"-- no-transaction") else (b"BEGIN;\n", b"COMMIT;\n")
        parts += [begin, m.sql.removeprefix(_BOM), b"\n;\n", _record(m).encode(), commit, f"\\echo {_MARK} {m.version}\n".encode()]
    return b"".join(parts)


def _psql(container: str, sql: bytes) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "exec", "-i", container, "sh", "-c", _PSQL], input=sql, capture_output=True,
                          check=False, timeout=TIMEOUT_S)


def apply(infra: list[dict], names: list[str], svc_dir: Path, repo_dir: Path, log: Callable[[str], None]) -> None:
    """Eksik gocleri uygular; basarisizlik yalniz uyari yazar, sunucu yine baslatilir."""
    databases = [(s, n) for s, n in zip(infra, names) if sidecars._dev_kind(sidecars._image_base(str(s.get("image") or ""))) == "postgres"]
    if len(databases) != 1:
        return
    found = migrations(svc_dir, repo_dir)
    if not found:
        return
    svc, container = databases[0]
    mounted = {Path(p).resolve() for p, target in svc.get("files") or [] if target.startswith(_INIT_DIR)}
    done = [m for m in found if m.path in mounted]
    try:
        known = _psql(container, b"SELECT version FROM _sqlx_migrations WHERE success;\n")  # tablo yoksa hata: hicbiri kayitli degil
        recorded = {int(x) for x in known.stdout.split() if x.isdigit()} if known.returncode == 0 else set()
        pending = [m for m in found if m not in done and m.version not in recorded]
        if not pending:
            return
        log(f"[MIGRATE] Fix #770: uygulama sqlx göçlerini kendisi çalıştırmıyor; {len(pending)} göç ({pending[0].path.name} ... "
            f"{pending[-1].path.name}) yan servis veritabanında uygulanıyor" + (f", {len(done)} tanesi compose ile kuruldu." if done else "."))
        res = _psql(container, script(pending, done))
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"[WARNING] sqlx göçleri çalıştırılamadı ({type(exc).__name__}); sunucu yine de başlatılıyor.")
        return
    applied = res.stdout.decode("utf-8", "replace").count(_MARK)
    if res.returncode == 0:
        log(f"[MIGRATE] {applied} sqlx göçü uygulandı.")
        return
    error = " ".join(res.stderr.decode("utf-8", "replace").split())[-300:]
    log(f"[WARNING] sqlx göçü başarısız ({applied}/{len(pending)} uygulandı); sunucu yine de başlatılıyor: {error}")
