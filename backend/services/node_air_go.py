"""Fix #870: calisma alani uyesinin `dev` betigi Go canli yukleme araci `air`'i cagiriyorsa o uye Go servisi olarak calisir.

Kanit (KunMoe/kun-galgame-forum 64b28f2): kok `dev` = `pnpm -F "./apps/**" --parallel run dev`; `apps/api` (`@apps/api`)
`dev` = `air`, klasorde go.mod ve `.air.toml` (`cmd = "go build -o ./tmp/server.exe ./cmd/server"`) var. `air` npm paketi
degildir; kapsayicida `sh: 1: air: not found` ile dusuyordu.

Kural yalniz kesin sinyalde calisir; belirsizlikte None doner ve komut ayni kalir:
  * calisilan paket calisma alani kokudur, kok `dev` betigi `air` cagirmiyor;
  * tam BIR uyenin `dev` betigi `air` ile basliyor, o klasorde go.mod ve cozulebilir bir main paketi var (hedef once
    `.air.toml` `cmd` satirindaki `./yol`, yoksa `cmd/*/main.go` taramasinda tek aday, yoksa kokte `package main`);
  * air disinda `dev` betigi olan TEK bir uye var (web servisi; ayri kalir, kendi betigiyle `--port` alir).
Go servisi mevcut Go planindan (analyze_polyglot: ana makinede Go yoksa golang kapsayicisi) gelir; yalniz `go run`
hedefi `.air.toml`dakiyle degistirilir ve yayimlanan port 127.0.0.1'e baglanir. Yalniz komut dizeleri uretilir.
"""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

_AIR_SCRIPT = re.compile(r"^(?:[A-Za-z_]\w*=\S*\s+)*air(?:\s|$)")
_AIR_CMD = re.compile(r"""^\s*cmd\s*=\s*(["'])(.*?)\1""", re.M)
_REL_TARGET = re.compile(r"^\./[A-Za-z0-9_][A-Za-z0-9_./-]*$")
_PACKAGE_MAIN = re.compile(r"^\s*package\s+main\b", re.M)


def _is_main_pkg(pkg: Path) -> bool:
    try:
        return any(_PACKAGE_MAIN.search(read_text_any(f)) for f in sorted(pkg.glob("*.go"))
                   if not f.name.endswith("_test.go"))
    except OSError:
        return False


def air_main_target(go_dir: Path) -> Optional[str]:
    """`go run` hedefi (`./cmd/x` ya da `.`): `.air.toml` cmd satiri > cmd/*/main.go tek aday > kokteki main paketi."""
    try:
        toml = read_text_any(go_dir / ".air.toml")
    except OSError:
        toml = ""
    m = _AIR_CMD.search(toml)
    if m:
        for tok in reversed(m.group(2).split()):
            if _REL_TARGET.match(tok) and ".." not in tok.split("/"):
                rel = tok[2:]
                if (go_dir / rel).is_dir() and _is_main_pkg(go_dir / rel):
                    return tok
                break
    cands = sorted(p.parent for p in (go_dir / "cmd").glob("*/main.go") if _is_main_pkg(p.parent))
    if len(cands) == 1:
        return "./" + cands[0].relative_to(go_dir).as_posix()
    if not cands and (go_dir / "main.go").is_file() and _is_main_pkg(go_dir):
        return "."
    return None


def _scripts(pkg: Path) -> dict:
    try:
        data = json.loads(read_text_any(pkg))
    except (OSError, ValueError, TypeError):
        return {}
    s = data.get("scripts") if isinstance(data, dict) else None
    return s if isinstance(s, dict) else {}


def air_go_split(repo_dir: Path, pkg_dir: Path, pm: str, web_port: int) -> Optional[tuple[dict, dict]]:
    """(web servisi, Go servisi) ya da None. `web` yalniz `run_command`/`working_dir`/`name`/`port` tasir."""
    from backend.services.detector_node import _WS_PKG_NAME, _pkg_name, _workspace_package_jsons, _ws_build_cmd, _ws_root
    if pm not in ("pnpm", "yarn"):
        return None
    ws_root = _ws_root(pkg_dir)
    if ws_root is None or ws_root.resolve() != pkg_dir.resolve():
        return None
    if _AIR_SCRIPT.match(str(_scripts(ws_root / "package.json").get("dev") or "").strip()):
        return None
    air, web = [], []
    for p in _workspace_package_jsons(ws_root):
        body = _scripts(p).get("dev")
        if not isinstance(body, str) or not body.strip():
            continue
        (air if _AIR_SCRIPT.match(body.strip()) else web).append(p)
    if len(air) != 1 or len(web) != 1:
        return None
    go_dir, web_pkg = air[0].parent, web[0]
    target = air_main_target(go_dir) if (go_dir / "go.mod").is_file() else None
    name = _pkg_name(web_pkg)
    if not target or not name or not _WS_PKG_NAME.match(name):
        return None
    from backend.services.polyglot import _go_main_target, analyze_polyglot
    go_port = web_port + 1
    stack = analyze_polyglot(go_dir, go_port, [], [])
    if stack is None or stack.framework not in ("go", "go_docker") or not stack.services or not stack.run_command:
        return None
    chosen = _go_main_target(go_dir)
    svc = dict(stack.services[0])
    run = svc["run_command"]
    if chosen != target:
        swapped = re.sub(rf"(go run(?: -\S+)*) {re.escape(chosen)}(?=\s|\"|$)", lambda m: f"{m.group(1)} {target}", run, count=1)
        if swapped == run:
            return None
        run = swapped
    run = run.replace(f" -p {go_port}:", f" -p 127.0.0.1:{go_port}:", 1)  # yalniz ana makine loopback'i
    rel = go_dir.resolve().relative_to(repo_dir.resolve()).as_posix()
    note = (f"Fix #870: '{rel}' uyesinin dev betiği Go aracı `air` çağırıyor (npm paketi değil); servis `go run {target}` "
            "ile (ana makinede Go yoksa Go kapsayıcısında, port yalnız 127.0.0.1'e) çalışır, web servisi ayrı kalır.")
    go_svc = {**svc, "id": "backend", "role": "backend", "name": f"Backend Service ({svc.get('framework', 'go').upper()})",
              "working_dir": rel, "run_command": run, "port": go_port, "enabled": True, "note": note}
    web_svc = {"working_dir": ".", "run_command": f"{_ws_build_cmd(pm, name, 'dev')} --port {web_port}", "port": web_port}
    return web_svc, go_svc
