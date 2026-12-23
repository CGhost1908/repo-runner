"""Fix #288: Rack/Sinatra (Rails DEGIL) uygulamasi kaynakta Redis/Memcached istemcisi kuruyor, deposunda compose yok.

Imza: pipes-digital/pipes (`Dalli::Client.new('localhost:11211')`, gem yuklenirken `Dalli::RingError: No server available`)
ve epistrephein/rubies (`Redis.new(url: ENV['REDIS_URL'])` -> `Redis::CannotConnectError ... 127.0.0.1:6379`). Yan servisler
yalniz compose'tan kuruldugu icin uygulama konteyneri bos bir loopback'e baglaniyordu.
Kural: Gemfile istemci gem'ini (redis / dalli) bildiriyor VE depo kaynaginda (spec/test/vendor haric) istemci kurucusu var VE
kurucu argumanlarinda loopback disi sabit bir sunucu adresi yoksa, Madde 7 pod'una resmi imajli bir yan servis eklenir
(`redis:7-alpine` :6379 / `memcached:1.6-alpine` :11211). Uygulama pod ag'ina katildigindan varsayilan localhost adresi
calisir; kaynak REDIS_URL / MEMCACHE_SERVERS okuyorsa ayni degisken yerel pod adresiyle verilir. Deger repodan gelmez,
parola yok, port yalniz 127.0.0.1'e bagli (Fix #48). Rails uygulamalari (gem 'rails' ya da bin/rails) ve compose zaten ayni
turde yan servis kuruyorsa bu modul devreye girmez: o projelerde davranis birebir ayni.
"""
import re
from pathlib import Path
from typing import Optional

_SKIP_DIRS = frozenset({"spec", "test", "tests", "features", "vendor", "node_modules", ".git", "bundle", "tmp", "log"})
_MAX_FILES = 300
_MAX_BYTES = 200_000
_LOOPBACK = ("localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0")

# anahtar -> (gem, kurucu deseni, imaj, port, kaynakta okunan ortam degiskeni -> yerel deger)
KINDS = {
    "redis": {"gem": "redis", "ctor": re.compile(r"\bRedis\.new\s*\(([^)]*)\)|\bRedis\.new\b(?!\s*\()"), "image": "redis:7-alpine",
              "port": 6379, "env": {"REDIS_URL": "redis://127.0.0.1:6379/0"}},
    "memcached": {"gem": "dalli", "ctor": re.compile(r"\bDalli::Client\.new\s*\(([^)]*)\)|\bDalli::Client\.new\b(?!\s*\()"),
                  "image": "memcached:1.6-alpine", "port": 11211, "env": {"MEMCACHE_SERVERS": "127.0.0.1:11211"}},
}
_QUOTED = re.compile(r"""['"]([^'"]+)['"]""")
_GEM_LINE = r"^\s*gem\s+['\"]{}['\"]"


def _is_rails(repo_dir: Path, gemfile_text: str) -> bool:
    return (repo_dir / "bin" / "rails").exists() or re.search(_GEM_LINE.format("rails"), gemfile_text, re.MULTILINE) is not None


def _sources(repo_dir: Path):
    seen = 0
    for path in sorted(repo_dir.rglob("*.rb")) + sorted(repo_dir.rglob("config.ru")):
        rel = path.relative_to(repo_dir).parts[:-1]
        if _SKIP_DIRS.intersection(rel) or path.is_symlink():
            continue
        seen += 1
        if seen > _MAX_FILES:
            return
        try:
            if path.stat().st_size > _MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        yield "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))  # yorum satirlari sayilmaz


def _remote_literal(args: str) -> bool:
    """Kurucu argumaninda loopback disi sabit adres (host:port ya da redis://host) var mi."""
    for lit in _QUOTED.findall(args or ""):
        host = re.sub(r"^[a-z]+://", "", lit).split("/")[0].rsplit("@", 1)[-1]
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if host and host not in _LOOPBACK and re.fullmatch(r"[\w.\-\[\]:]+", host) and ("." in host or "://" in lit or ":" in lit):
            return True
    return False


def detect(repo_dir: Path) -> list[str]:
    """Kurulacak yan servis turleri (sirali): ['redis'] / ['memcached'] / ikisi / []."""
    gemfile = repo_dir / "Gemfile"
    if not gemfile.is_file():
        return []
    gem_text = gemfile.read_text(encoding="utf-8", errors="ignore")
    if _is_rails(repo_dir, gem_text):
        return []
    wanted = {k: v for k, v in KINDS.items() if re.search(_GEM_LINE.format(v["gem"]), gem_text, re.MULTILINE)}
    if not wanted:
        return []
    found: dict[str, bool] = {}      # tur -> kurucu goruldu
    remote: set[str] = set()
    for text in _sources(repo_dir):
        for kind, spec in wanted.items():
            for m in spec["ctor"].finditer(text):
                found[kind] = True
                if _remote_literal(m.group(1) or ""):
                    remote.add(kind)
    return [k for k in KINDS if found.get(k) and k not in remote]


def _reads(repo_dir: Path, name: str) -> bool:
    return any(name in text for text in _sources(repo_dir))


def services(repo_dir: Path) -> list[dict]:
    """`sidecars.infra_services` ile ayni bicimde yan servis girdileri."""
    out = []
    for kind in detect(repo_dir):
        spec = KINDS[kind]
        out.append({
            "name": kind, "image": spec["image"], "env": [], "auth_defaults": [], "command": [],
            "ports": [spec["port"]], "port_pairs": [(spec["port"], spec["port"])],
            "app_env": {k: v for k, v in spec["env"].items() if _reads(repo_dir, k)},
        })
    return out


def filter_new(found: list[dict], existing: list[dict]) -> list[dict]:
    """Compose ayni turde (redis/valkey/keydb ya da memcached) yan servis kuruyorsa o tur eklenmez."""
    def has(entries, *keys):
        return any(any(k in e["image"] for k in keys) for e in entries)
    return [s for s in found
            if not (s["name"] == "redis" and has(existing, "redis", "valkey", "keydb"))
            and not (s["name"] == "memcached" and has(existing, "memcached"))]
