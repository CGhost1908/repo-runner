"""Fix #559: kapsayicida tek `dev` betigi arka ucla birlikte vite arayuzunu de aciyorsa arayuz portu da yayimlanir.

Kanit (usetrmnl/kuroshiro, 23bd316.log:10,304,305,1217,1233): `dev` = `concurrently "pnpm run dev:ui" "pnpm run dev:api"`,
`dev:ui` = `... pnpm --filter ./packages/ui dev` = `vite`. docker yalniz 8308'i (API, kok 404) yayimladi; vite
kapsayicinin yalniz localhost:5173'unu dinliyordu. Depo dosyasina dokunulmaz: ayni kapsayicida kucuk bir node iletici
0.0.0.0:<ic port> -> localhost:<vite portu> baglar, ana makinede port 127.0.0.1'e yayimlanir (process_runner #233).
"""
import json
import re
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

from backend.services.stack_info import read_text_any

VITE_PORT = 5173
UI_PORT_OFFSET = 1000  # ana makine portu = uygulama portu + 1000: ayni anda kosan iki uygulama cakismaz
INNER_OFFSET = 10000  # iletici, vite'in kendi portunu tutmaz (vite dolu portta baska porta kayar)
_RUN = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?P<opts>(?:(?:--filter|-F|--prefix|--cwd|-C|-w|--workspace)[= ]\S+\s+)*)"
                  r"(?:run\s+)?(?P<name>[\w:.-]+)")
_TARGET = re.compile(r"(?:--filter|-F|--prefix|--cwd|-C|-w|--workspace)[= ](\S+)")
_VITE = re.compile(r"(?:^|&&\s*|\s)vite(?:\s+(?:dev|serve))?(?P<args>(?:\s+-[^&|;]*)?)\s*(?:$|&&|;)")
_CONFIG_PORT = re.compile(r"\bserver\s*:\s*\{[^{}]*?\bport\s*:\s*(\d{2,5})\b", re.S)
_FORWARD = ("require(/net/.source).createServer(c=>{const s=require(/net/.source).connect(%d,/localhost/.source);"
            "c.on(/error/.source,()=>s.destroy());s.on(/error/.source,()=>c.destroy());c.pipe(s).pipe(c)}).listen(%d)")


class UiPort(NamedTuple):
    host: int
    inner: int
    vite: int


def _scripts(package: Path) -> dict:
    try:
        data = json.loads(read_text_any(package / "package.json"))
    except (OSError, ValueError):
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return scripts if isinstance(scripts, dict) else {}


def _package_dir(root: Path, current: Path, target: str) -> Optional[Path]:
    """`./packages/ui`, `apps/web` ya da paket adi (`kuroshiro-ui`) -> depo icindeki klasor."""
    target = target.strip("\"'").removesuffix("...")
    path = (current / target).resolve()
    if path.is_relative_to(root) and (path / "package.json").is_file():
        return path
    for package in (p for pattern in ("*/package.json", "*/*/package.json") for p in root.glob(pattern)):
        if re.search(rf'"name"\s*:\s*"{re.escape(target)}"', read_text_any(package)):
            return package.parent
    return None


def _leaves(root: Path, directory: Path, name: str, depth: int = 0) -> Iterator[tuple[Path, str]]:
    """Betigin sonunda gercekten calistirdigi (klasor, komut) yapraklari."""
    body = _scripts(directory).get(name)
    if not isinstance(body, str) or depth > 4:
        return
    calls = []
    for match in _RUN.finditer(body):
        target = _TARGET.search(match.group("opts"))
        where = _package_dir(root, directory, target.group(1)) if target else directory
        if where and match.group("name") in _scripts(where):
            calls.append((where, match.group("name")))
    if not calls:
        yield directory, body
    for where, script in calls:
        yield from _leaves(root, where, script, depth + 1)


def _vite_port(directory: Path, args: str) -> int:
    flag = re.search(r"--port[= ](\d{2,5})\b", args)
    if flag:
        return int(flag.group(1))
    config = next((p for p in sorted(directory.glob("vite.config.*")) if p.is_file()), None)
    found = _CONFIG_PORT.search(read_text_any(config)) if config else None
    return int(found.group(1)) if found else VITE_PORT


def ui_port(package_dir: Path, run_command: str, port: int) -> Optional[UiPort]:
    """Birden cok sunucu baslatan betikteki TEK vite; arayuz tek basinaysa (ana port odur) None."""
    match = re.match(r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?([\w:.-]+)", run_command)
    if not match:
        return None
    root = package_dir.resolve()
    leaves = list(dict.fromkeys(_leaves(root, root, match.group(1))))
    vites = [(d, m.group("args")) for d, body in leaves if (m := _VITE.search(body))]
    if len(vites) != 1 or len(leaves) < 2:
        return None
    vite = _vite_port(*vites[0])
    if vite == port:
        return None
    return UiPort(port + UI_PORT_OFFSET, vite + INNER_OFFSET if vite + INNER_OFFSET < 65536 else vite - 1000, vite)


def with_forwarder(run: str, ui: UiPort) -> str:
    """Iletici arka planda, uygulama onde; tirnak ve `$` icermez (betik `sh -c "..."` icinde gecer)."""
    return f"{{ node -e '{_FORWARD % (ui.vite, ui.inner)}' & {run}; }}"
