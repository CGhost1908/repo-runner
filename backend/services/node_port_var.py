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


def app_port_var(pkg_dir: Path, run_command: Optional[str] = None) -> Optional[str]:
    """Betiklerin okudugu tek uygulamaya ozgu `X_PORT` adi; belirsiz ya da yoksa None."""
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
