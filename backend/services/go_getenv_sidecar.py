"""Fix #492: Go uygulamasi veritabani girisini yalniz `os.Getenv("DB_HOST")` ... ile okuyor -> yan servis ve ortam.

Imza (mukulmantosh/go-ecommerce-app): README `docker run ... postgres` ve DB_HOST/DB_USERNAME/DB_PASSWORD/DB_NAME/DB_PORT
diyor, deger vermiyor; gunluk `Invalid DB Port`. Bu degerler bir hizmet anahtari degil, kendi kurulan bos veritabaninin
girisidir; uygulama tablolari kendisi kuruyor.
Kural: compose yok, .env* bu anahtarlari tanimlamiyor; TEK Go dosyasi hem tek bir sunucu surucusu (postgres ya da mysql)
aliyor hem sunucu/kullanici/parola/ad/port anahtarlarinin besini de `os.Getenv` ile okuyor; README sunucu anahtarini aniyor.
Uretilen parola yalniz yan servisindir. JWT_SECRET gibi diger degerler doldurulmaz.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import disposable_db

_GETENV = re.compile(r"os\.Getenv\(\s*\"([A-Z][A-Z0-9_]*)\"\s*\)")
_PREFIX = r"(?:DB|DATABASE|POSTGRES|POSTGRESQL|PG|MYSQL)_?"
_FIELD = {"host": re.compile(_PREFIX + r"(?:HOST|SERVER|ADDRESS)"), "user": re.compile(_PREFIX + r"(?:USER|USERNAME)"),
          "password": re.compile(_PREFIX + r"(?:PASS|PASSWORD)"), "db": re.compile(_PREFIX + r"(?:NAME|DB|DATABASE|DBNAME)"),
          "port": re.compile(_PREFIX + r"PORT")}
_DRIVER = {"postgres": re.compile(r"\"(?:gorm\.io/driver/postgres|github\.com/lib/pq|github\.com/jackc/pgx[\w/]*)\""),
           "mysql": re.compile(r"\"(?:gorm\.io/driver/mysql|github\.com/go-sql-driver/mysql)\"")}
_SKIP = {"vendor", "node_modules", "testdata", ".git"}
_READMES = ("README.md", "readme.md", "Readme.md", "README.rst")
DB_NAME = "app"
MAX_FILES, MAX_BYTES = 400, 300_000


def _go_files(repo_dir: Path):
    seen = 0
    stack = [repo_dir]
    while stack and seen < MAX_FILES:
        for path in sorted(stack.pop().iterdir()):
            if path.is_symlink():
                continue
            if path.is_dir() and path.name not in _SKIP and not path.name.startswith("."):
                stack.append(path)
            elif path.suffix == ".go" and not path.name.endswith("_test.go") and path.stat().st_size <= MAX_BYTES:
                seen += 1
                yield path


def _keys(repo_dir: Path) -> Optional[tuple[str, dict[str, str]]]:
    """(tur, alan -> ortam anahtari) ya da None (hic yok / birden cok dosya / belirsiz)."""
    found = []
    for path in _go_files(repo_dir):
        text = path.read_text(encoding="utf-8", errors="ignore")
        kinds = [k for k, rx in _DRIVER.items() if rx.search(text)]
        names = list(dict.fromkeys(_GETENV.findall(text)))
        fields = {f: hits[0] for f, rx in _FIELD.items() if len(hits := [n for n in names if rx.fullmatch(n)]) == 1}
        if len(kinds) == 1 and len(fields) == len(_FIELD):
            found.append((kinds[0], fields))
    return found[0] if len(found) == 1 else None


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    from backend.services.env_loopback_sidecar import env_values, has_compose
    if not (repo_dir / "go.mod").is_file() or has_compose(repo_dir) or disposable_db.under_other_compose(repo_dir):
        return []
    try:
        spec = _keys(repo_dir)
    except OSError:
        return []
    if spec is None or disposable_db.has(spec[0], existing):
        return []
    kind, keys = spec
    readme = "\n".join((repo_dir / n).read_text(encoding="utf-8", errors="ignore") for n in _READMES if (repo_dir / n).is_file())
    if keys["host"] not in readme or any(env_values(repo_dir).get(k) for k in keys.values()):
        return []
    password = disposable_db.generated_password(str(repo_dir.resolve()))
    entry = disposable_db.service(kind, kind, disposable_db.GENERATED_USER, password, DB_NAME)
    if entry is None:
        return []
    entry["app_env"] = {keys["host"]: "127.0.0.1", keys["port"]: str(disposable_db.PORT[kind]), keys["db"]: DB_NAME,
                        keys["user"]: disposable_db.GENERATED_USER, keys["password"]: password}
    entry["native_env"] = True
    return [entry]
