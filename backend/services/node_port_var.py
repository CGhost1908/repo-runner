"""Fix #307: package.json betigi uygulamaya ozgu bir port degiskeni okuyorsa (`${X_PORT:-N}`), arac portu o degiskene de verilir.

Imza (usetrmnl/kuroshiro, kayit 1149, 4731182.log:271): kok `dev` = concurrently ["dev:ui", "dev:api"]; `dev:ui` =
`wait-on tcp:${KUROSHIRO_PORT:-3000} && pnpm --filter ./packages/ui dev`. Arka uc KUROSHIRO_PORT'u (varsayilan 3000)
dinler, arac ise yalniz PORT=8301 verdi: arka uc 3000'de acildi, saglik hedefi 8301 yanit vermedi, Vite (5173) ise
arka ucu beklerken hic baslamadi. Ayrim: `wait-on`/`${X_PORT:-N}` hedefi bekleyen/okuyan uygulamanin kendi portudur;
Vite'in 5173'u ya da komuttaki `--port` bayragi bu degiskeni etkilemez.

Kural yalniz kesin sinyalde calisir; belirsizlikte komut ayni kalir:
  * calistirilan betikten (`<pm> run ad` yonlendirmeleriyle en cok 3 derinlik) erisilen betiklerde `${AD:-sayi}` var;
  * AD `_PORT` ile biter, PORT degildir, veritabani/onbellek/posta/proxy tarzi harici servis adi gecmez;
  * AD komutta ve betiklerde zaten atanmamis (`AD=...`), tam bir tane aday var (birden cok ise belirsizdir).
Yalniz komut dizesi / konteyner `-e` degeri uretilir; dosya sistemine yazilmaz.

Fix #745: ikinci sinyal, ortam ORNEGI dosyasi (`template.env` / `.env.example` ...) tek bir web portu degiskeni bildiriyor
(`API_PORT`, `APP_PORT`, `SERVER_PORT`, `HTTP_PORT`, `WEB_PORT`), kaynak onu `process.env.AD` ile okuyor ve hicbir kaynak
`process.env.PORT` okumuyor. Imza: Nerimity/nerimity-server (4866749): `template.env` `API_PORT=8080`, `src/common/env.ts:20`
`parseInt(process.env.API_PORT)`; arac yalniz PORT=8301 verdi, API :8080'de acildi (`listening on *:8080`), saglik hedefi
:8301 300 sn yanit vermedi. `dotenv` surec ortamini ezmez, bu yuzden degiskeni komuta vermek yeter. Belirsizlikte (birden cok
aday, PORT okunuyor, kaynak okumuyor) komut ayni kalir.
"""
import json
import re
from pathlib import Path
from typing import Optional

_VAR = re.compile(r"\$\{([A-Z][A-Z0-9_]*_PORT):-(\d{2,5})\}")
_EXTERNAL = re.compile(r"(?:^|_)(?:DB|DATABASE|POSTGRES|PG|MYSQL|MARIADB|MONGO|MONGODB|REDIS|SMTP|MAIL|AMQP|RABBITMQ|KAFKA|"
                       r"PROXY|DEBUG|INSPECT|INSPECTOR|HMR|WS|LDAP|ELASTIC|MEMCACHED)(?:_|$)")
_RUN_REF = re.compile(r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?([A-Za-z0-9:._-]+)")
_ROOT_SCRIPTS = ("dev", "start", "serve")
_DECLARED_NAMES = ("API_PORT", "APP_PORT", "SERVER_PORT", "HTTP_PORT", "WEB_PORT")
_ENV_SAMPLES = (".env", ".env.example", ".env.sample", ".env.template", "template.env", "example.env", "sample.env")
_SRC_SUFFIX = frozenset({".ts", ".js", ".mjs", ".cjs", ".mts", ".cts"})
_SRC_SKIP = frozenset({"node_modules", "dist", "build", ".git", "test", "tests", "__tests__", "coverage", ".next", ".nuxt",
                       "testdata", "fixtures", "__fixtures__"})  # Fix #831: ornek/test verisi deponun uygulamasi degildir
_MAX_SRC_FILES = 3000  # Fix #831: cok paketli depoda (1400+ .ts) uygulama kaynagi ilk 400 dosyanin disinda kaliyordu


def _scripts(pkg_dir: Path) -> dict:
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return {}
    raw = data.get("scripts") if isinstance(data, dict) else None
    return {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}


def _reachable(scripts: dict, start: str) -> list[str]:
    seen, order, frontier = {start}, [start], [start]
    for _ in range(3):
        nxt = []
        for name in frontier:
            for ref in _RUN_REF.findall(scripts.get(name, "")):
                if ref in scripts and ref not in seen:
                    seen.add(ref)
                    order.append(ref)
                    nxt.append(ref)
        frontier = nxt
    return order


def _declared_port_name(pkg_dir: Path) -> Optional[str]:
    """Fix #745: ortam ornegi tek web portu degiskeni bildiriyor, kaynak onu okuyor ve PORT'u okumuyorsa o ad; yoksa None."""
    declared: set[str] = set()
    for name in _ENV_SAMPLES:
        try:
            text = (pkg_dir / name).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        declared.update(m.group(1) for m in re.finditer(r"^\s*(?:export\s+)?(" + "|".join(_DECLARED_NAMES) + r")\s*=", text, re.M))
    if len(declared) != 1:
        return None
    var = next(iter(declared))
    read_var, read_port, seen = False, False, 0
    stack = [pkg_dir / "src"] if (pkg_dir / "src").is_dir() else [pkg_dir]
    while stack and seen < _MAX_SRC_FILES:
        try:
            entries = sorted(stack.pop().iterdir())
        except OSError:
            continue
        for path in entries:
            if path.is_dir():
                if path.name not in _SRC_SKIP:
                    stack.append(path)
            elif path.suffix in _SRC_SUFFIX:
                seen += 1
                try:
                    code = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                # Fix #831: yapilandirma servisi (`config.get('API_PORT')`, Nest ConfigService/zod semasi) de okuma sayilir
                read_var = read_var or bool(re.search(
                    rf"process\.env\.{var}\b|process\.env\[\s*['\"]{var}['\"]|\.(?:get|getOrThrow)(?:<[^>()]*>)?\(\s*['\"]{var}['\"]", code))
                read_port = read_port or bool(re.search(r"process\.env\.PORT\b|process\.env\[\s*['\"]PORT['\"]", code))
    return var if read_var and not read_port else None


def app_port_var(pkg_dir: Path, run_command: Optional[str] = None) -> Optional[str]:
    """Betiklerin okudugu tek uygulamaya ozgu `X_PORT` adi (Fix #745: yoksa ortam ornegi + kaynak); belirsiz ya da yoksa None."""
    scripts = _scripts(pkg_dir)
    start = next((s for s in _ROOT_SCRIPTS if s in scripts), None)
    if run_command:
        m = re.search(r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?([A-Za-z0-9:._-]+)", run_command)
        if m and m.group(1) in scripts:
            start = m.group(1)
    if start is None:
        return None
    names: set[str] = set()
    body = " ".join(scripts[n] for n in _reachable(scripts, start))
    for m in _VAR.finditer(body):
        if m.group(1) != "PORT" and not _EXTERNAL.search(m.group(1)):
            names.add(m.group(1))
    if not names:
        name = _declared_port_name(pkg_dir)
        if name and not re.search(rf"(?<![\w]){name}=", body) and not (run_command and re.search(rf"(?<![\w]){name}=", run_command)):
            return name
        return None
    if len(names) != 1:
        return None
    name = next(iter(names))
    if re.search(rf"(?<![\w]){name}=", body) or (run_command and re.search(rf"(?<![\w]){name}=", run_command)):
        return None
    return name


def with_app_port_var(pkg_dir: Path, run_command: Optional[str], port: Optional[int]) -> Optional[str]:
    if not run_command or not port:
        return run_command
    name = app_port_var(pkg_dir, run_command)
    return f"{name}={port} {run_command}" if name else run_command
