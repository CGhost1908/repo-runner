"""Fix #660: calistirilan betik kendi veritabanini `docker compose up` ile aciyorsa ayni port icin yan servis kurulmaz.

Imza: shipkeepdev/shipkeep (380951c.log:195,197): `pnpm run dev` -> `pnpm dev:infra && ...` ->
`docker compose --project-directory . -f deploy/dev/compose.yml up -d --wait` 5432'yi kendisi yayimlar. Compose dosyasi derin bir
klasorde oldugu icin #363 depoyu compose'suz sayip `.env`deki localhost:5432 icin ikinci bir PostgreSQL aciyordu; port once bizde
kaldigindan betigin compose'u `port is already allocated` ile duserdi.
Kural: komut ana makinede kosan bir paket betigi ise betik zinciri izlenir; `docker compose ... up` satirinin actigi servislerin
ana makine portlari okunur ve o portu isteyen yan servis listeden cikar. Baska portlardaki yan servisler ve kapsayicida kosan
uygulama (icinde docker yoktur) degismez. Yalniz depo icindeki compose dosyalari okunur; hicbir sey calistirilmaz.
"""
import json
import re
from pathlib import Path

from backend.services import sidecars

MAX_HOPS = 4
_ENV_PREFIX = re.compile(r"^(?:[A-Za-z_]\w*=\S*\s+)+")
_PM_SCRIPT = re.compile(r"^(?:pnpm|npm|yarn|bun)\s+(?:run\s+)?([\w:.-]+)")
_COMPOSE = re.compile(r"^docker(?:\s+compose|-compose)\s+(.*)$")
_GLOBAL_WITH_VALUE = {"-f", "--file", "-p", "--project-name", "--project-directory", "--profile", "--env-file", "--ansi",
                      "--progress", "--parallel"}
_UP_WITH_VALUE = {"--scale", "-t", "--timeout", "--wait-timeout", "--pull", "--exit-code-from", "--attach", "--no-attach"}


def _steps(command: str) -> list[str]:
    return [_ENV_PREFIX.sub("", s.strip()) for s in re.split(r"&&|\|\||;", command) if s.strip()]


def _scripts(folder: Path) -> dict:
    try:
        data = json.loads((folder / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return {k: v for k, v in scripts.items() if isinstance(v, str)} if isinstance(scripts, dict) else {}


def _compose_ups(command: str, scripts: dict, hops: int = 0) -> list[list[str]]:
    """Komutun (betik zinciri dahil) calistirdigi `docker compose` cagrilarinin argumanlari."""
    found: list[list[str]] = []
    for step in _steps(command):
        if m := _COMPOSE.match(step):
            found.append([w.strip("'\"") for w in m.group(1).split()])
        elif hops < MAX_HOPS and (m := _PM_SCRIPT.match(step)) and m.group(1) in scripts:
            name = m.group(1)
            for hook in (f"pre{name}", name):
                found += _compose_ups(scripts.get(hook, ""), scripts, hops + 1)
    return found


def _parse(args: list[str]) -> tuple[list[str], list[str]] | None:
    """(-f dosyalari, `up`tan sonra adi yazilan servisler); `up` degilse None."""
    files, i = [], 0
    while i < len(args) and args[i].startswith("-"):
        name, eq, value = args[i].partition("=")
        if name in _GLOBAL_WITH_VALUE and not eq:
            i += 1
            value = args[i] if i < len(args) else ""
        if name in ("-f", "--file") and value:
            files.append(value)
        i += 1
    if i >= len(args) or args[i] != "up":
        return None
    named, skip = [], False
    for word in args[i + 1:]:
        if skip:
            skip = False
        elif word.startswith("-"):
            skip = word in _UP_WITH_VALUE
        else:
            named.append(word)
    return files, named


def _started(services: dict, named: list[str]) -> list[dict]:
    """Adi yazilanlar ve `depends_on` ile gelenler; ad yoksa profilsiz butun servisler."""
    if not named:
        return [s for s in services.values() if isinstance(s, dict) and not s.get("profiles")]
    seen, queue = {}, list(named)
    while queue:
        name = queue.pop()
        svc = services.get(name)
        if name not in seen and isinstance(svc, dict):
            seen[name] = svc
            queue += [str(d) for d in svc.get("depends_on") or []]
    return list(seen.values())


def owned_ports(cmd: list[str], folder: Path, repo_dir: Path) -> set[int]:
    """Komutun kendi compose'unun ana makinede yayimlayacagi portlar; betik compose acmiyorsa bos."""
    if not cmd or cmd[0] == "docker":
        return set()
    return _ports(" ".join(cmd), folder, repo_dir)


def _ports(command: str, folder: Path, repo_dir: Path) -> set[int]:
    root, ports = repo_dir.resolve(), set()
    for args in _compose_ups(command, _scripts(folder)):
        if (parsed := _parse(args)) is None:
            continue
        files, named = parsed
        paths = [folder / f for f in files] or [folder / f for f in sidecars.COMPOSE_FILES if (folder / f).is_file()][:1]
        variables = sidecars.compose_variables(repo_dir)
        for path in paths:
            if not path.resolve().is_relative_to(root) or not path.is_file():
                continue
            services = sidecars._load_compose(path, repo_dir).get("services")
            for svc in _started(services if isinstance(services, dict) else {}, named):
                pairs = [sidecars._port_pair(sidecars._resolved_port(p, variables)) for p in svc.get("ports") or []]
                ports |= {pair[0] for pair in pairs if pair}
    return ports


def without_owned(infra: list[dict], cmd: list[str], folder: Path, repo_dir: Path, log) -> list[dict]:
    """Betigin kendi compose'unun actigi portlari isteyen yan servisleri cikarir."""
    ports = owned_ports(cmd, folder, repo_dir) if infra else set()
    kept = [s for s in infra if not {h for h, _ in sidecars._pairs(s)} & ports]
    if dropped := [s["name"] for s in infra if s not in kept]:
        log(f"[SIDECAR] {', '.join(dropped)} kurulmadı: çalıştırılan betik bunu kendi docker compose'u ile açıyor (Fix #660)")
    return kept


# Fix #864: kapsayicida `docker` yoktur; `docker compose up` adimi yalniz yan servisler o portlari zaten veriyorsa ve zincirdeki
# her compose cagrisi `up` ise bos gecilir (taklit her `docker ...` cagrisina 0 ve uyari verir; yalniz bu kosulda konur).
_SHIM = ("printf '#!/bin/sh\\necho \"UYARI: kapsayicida docker yok; compose servisleri Runner yan servisleri olarak "
         "acik (Fix #864)\"\\nexit 0\\n' > /usr/local/bin/docker && chmod +x /usr/local/bin/docker && ")


def with_compose_skipped(cmd: list[str], infra: list[dict], folder: Path, repo_dir: Path, log) -> list[str]:
    """`docker run ... sh -c "<betik>"`: betik zinciri `docker compose up` calistiriyor ve o servislerin ana makine portlarindan
    biri bizim yan servislerimizde varsa kapsayiciya `docker compose up`i bos geciren bir `docker` konur; yoksa cmd aynen doner."""
    if len(cmd) < 3 or cmd[0] != "docker" or cmd[-2] != "-c" or not infra or "/usr/local/bin/docker" in cmd[-1]:
        return cmd
    calls = _compose_ups(cmd[-1], _scripts(folder))
    if not calls or any(_parse(a) is None for a in calls):
        return cmd
    ours = {h for s in infra for h, _ in sidecars._pairs(s)}
    if not _ports(cmd[-1], folder, repo_dir) & ours:
        return cmd
    log("[SIDECAR] betik kapsayıcıda `docker compose up` çağırıyor; docker kapsayıcıda yok, bu servisler yan servis olarak zaten açık: "
        "adım atlanıyor (Fix #864)")
    return [*cmd[:-1], f"{_SHIM}{cmd[-1]}"]
