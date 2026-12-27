"""Fix #312: Node uygulamasi yerel MongoDB bekliyor ama depoda MongoDB kuran compose yok -> pod'a atilabilir `mongo` yan servisi.

Imza: OpenUserJS/OpenUserJS.org (`models/settings.json`: `mongodb://dev:...@localhost/<db>`; `app.js`: `CONNECT_STRING || settings.connect`)
-> `MongooseError: Operation strategies.find() buffering timed out after 10000ms` (start_unknown). Yan servisler yalniz compose'tan
kuruldugu icin uygulama bos bir localhost'a baglaniyordu.
Kural (hepsi birden): package.json `mongoose` ya da `mongodb` bagimliligini bildiriyor VE ortam/yapilandirma dosyalarinda yerel bir
`mongodb://localhost|127.0.0.1` adresi ya da `MONGO*_URI|URL` anahtari var VE taranan dosyalarda uzak (Atlas/`+srv`/baska sunucu)
bir MongoDB adresi YOK VE compose zaten bir mongo imaji kurmuyor. Hicbiri degilse davranis birebir ayni (None / []).
Davranis: resmi `mongo` imaji Madde 7 pod'una eklenir (port yalniz 127.0.0.1'e yayimlanir, cakisma #212 ile cozulur). Kimlik
bilgisi uydurulmaz: yapilandirma adresi kullanici/parola veriyorsa AYNI degerler yalniz bu yerel, atilabilir sunucuda kullanici olarak
yaratilir (gecici sunucu ayri portta, sonra asil sunucu); adres kullanici vermiyorsa parolasiz varsayilan sunucu. `MONGO*_URI|URL`
anahtarlari pod ici adrese (127.0.0.1) baglanir; yapilandirma dosyalari degistirilmez.
"""
import json
import re
from pathlib import Path
from typing import Optional

IMAGE = "mongo:6"
SERVICE_NAME = "mongo"
DEFAULT_PORT = 27017
_MAX_BYTES = 200_000
_DOTENVS = (".env", ".env.example", ".env.sample", ".env.template", ".env.development", ".env.local")
_CONFIG_DIRS = ("", "config", "configs", "src/config", "server/config", "models", "settings")
_CONFIG_SUFFIXES = (".json", ".yaml", ".yml", ".js", ".cjs", ".mjs", ".ts")
_SKIP_FILES = frozenset({"package.json", "package-lock.json", "tsconfig.json", "jsconfig.json"})
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})
_SAFE = re.compile(r"[A-Za-z0-9_.-]+")
_URI = re.compile(
    r"mongodb(?P<srv>\+srv)?://(?:(?P<user>[^:@/\s'\"`]+)(?::(?P<pw>[^@/\s'\"`]*))?@)?"
    r"(?P<host>\[[^\]\s]+\]|[^/\s'\"`?:,@]+)(?::(?P<port>\d+))?(?P<more>,[^/\s'\"`?]*)?(?:/(?P<db>[^\s'\"`?]*))?")
_KEY = re.compile(r"^\s*(?:export\s+)?(MONGO\w*_(?:URI|URL))\s*=\s*(.*?)\s*$", re.MULTILINE)


def _has_driver(repo_dir: Path) -> bool:
    try:
        data = json.loads((repo_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    deps = {}
    for field in ("dependencies", "devDependencies"):
        if isinstance(data.get(field), dict):
            deps.update(data[field])
    return "mongoose" in deps or "mongodb" in deps


def _read(path: Path) -> Optional[str]:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def _scan(repo_dir: Path) -> tuple[list[tuple[str, str]], list[re.Match]]:
    """(dotenv'deki MONGO*_URI/URL anahtarlari [(anahtar, deger)], tum dosyalardaki mongodb:// eslesmeleri)."""
    keys: list[tuple[str, str]] = []
    uris: list[re.Match] = []
    for name in _DOTENVS:
        text = _read(repo_dir / name)
        if text is None:
            continue
        keys += [(m.group(1), m.group(2).strip().strip("\"'")) for m in _KEY.finditer(text)]
        uris += list(_URI.finditer(text))
    for rel in _CONFIG_DIRS:
        base = repo_dir / rel if rel else repo_dir
        if not base.is_dir():
            continue
        for path in sorted(base.iterdir()):
            if path.name in _SKIP_FILES or path.suffix not in _CONFIG_SUFFIXES or path.name.endswith(".min.js"):
                continue
            if (text := _read(path)) is not None:
                uris += list(_URI.finditer(text))
    return keys, uris


def _is_local(m: re.Match) -> bool:
    return not m.group("srv") and not m.group("more") and (m.group("host") or "").lower() in _LOCAL_HOSTS


def _compose_has_mongo(existing: list[dict]) -> bool:
    return any("mongo" in str(s.get("image", "")) for s in existing)


def _spec(repo_dir: Path) -> Optional[dict]:
    """Kural kosulu saglaniyorsa {port, user, pw, db, keys}; saglanmiyorsa None."""
    if not _has_driver(repo_dir):
        return None
    keys, uris = _scan(repo_dir)
    if any(not _is_local(m) for m in uris):
        return None  # uzak adres (Atlas vb.) insan girdisi: yerel sunucu o adresi karsilamaz
    local = [m for m in uris if _is_local(m)]
    if not local and not keys:
        return None
    first = next((m for m in local if m.group("port")), local[0] if local else None)
    port = int(first.group("port")) if first is not None and first.group("port") else DEFAULT_PORT
    cred = next((m for m in local if m.group("user")), None)
    user = pw = db = None
    if cred is not None and cred.group("pw") and _SAFE.fullmatch(cred.group("user")) and _SAFE.fullmatch(cred.group("pw")):
        user, pw = cred.group("user"), cred.group("pw")
        db = cred.group("db") if cred.group("db") and _SAFE.fullmatch(cred.group("db")) else None
    return {"port": port, "user": user, "pw": pw, "db": db, "keys": keys}


def _create_user_command(spec: dict) -> list[str]:
    """Gecici sunucuda (ayri port) kullaniciyi yarat, kapat, asil sunucuyu ac. Degerler `_SAFE` ile dogrulanmistir."""
    tmp = 27018 if spec["port"] != 27018 else 27019
    js = (f"db.getSiblingDB('admin').createUser({{user:'{spec['user']}',pwd:'{spec['pw']}',roles:['root']}});")
    if spec["db"]:
        js += (f"db.getSiblingDB('{spec['db']}').createUser({{user:'{spec['user']}',pwd:'{spec['pw']}',"
               f"roles:[{{role:'readWrite',db:'{spec['db']}'}}]}});")
    script = (f"mongod --fork --logpath /tmp/rr-init.log --dbpath /data/db --bind_ip 127.0.0.1 --port {tmp} >/dev/null && "
              f"mongosh --quiet --port {tmp} --eval \"{js}\" >/dev/null && mongod --shutdown --dbpath /data/db >/dev/null && "
              f"exec mongod --bind_ip_all --port {spec['port']}")
    return ["sh", "-c", script]


def _local_uri(val: str, port: int) -> str:
    """Anahtarin degerini pod ici adrese cevir: kullanici/parola/veritabani korunur, yalniz sunucu 127.0.0.1:<port> olur."""
    m = _URI.search(val or "")
    if m is None or not _is_local(m):
        return f"mongodb://127.0.0.1:{port}"
    userinfo = ""
    if m.group("user"):
        userinfo = m.group("user") + (f":{m.group('pw')}" if m.group("pw") is not None else "") + "@"
    return f"mongodb://{userinfo}127.0.0.1:{port}" + (f"/{m.group('db')}" if m.group("db") else "") + val[m.end():]


def service(repo_dir: Path, existing: Optional[list[dict]] = None) -> Optional[dict]:
    """`sidecars.infra_services` ile ayni bicimde yan servis; kosul yoksa (ya da compose mongo kuruyorsa) None."""
    if _compose_has_mongo(existing or []):
        return None
    spec = _spec(repo_dir)
    if spec is None:
        return None
    port = spec["port"]
    return {
        "name": SERVICE_NAME,
        "image": IMAGE,
        "env": [],
        "auth_defaults": [],
        "command": _create_user_command(spec) if spec["user"] else [],
        "ports": [port],
        "port_pairs": [(port, port)],
        "app_env": {k: _local_uri(v, port) for k, v in spec["keys"]},
    }
