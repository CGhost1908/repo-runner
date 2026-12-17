"""StackDetector parcasi: package.json inceleme ve frontend alt servisi bulma."""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import (  # noqa: F401
    PY_PROJECT_FILES, PY_SERVICE_DIRS, StackInfo, find_python_service_dir, find_requirements, read_text_any,
)


_SCRIPT_PORT_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])PORT=|(?<!\S)--port(?:=|\s+)|(?<!\S)-p(?:=|\s+))(\d+)(?=$|[\s;|&\"'])"
)


def _pm_script_cmd(pm: str, script: str) -> str:
    """Fix #87: paket yoneticisine uygun betik komutu. npm'de yalniz 'start' kisayoldur; 'npm dev' gecersizdir."""
    if pm == "bun":
        return f"bun run {script}"
    if script == "start":
        return f"{pm} start"
    return f"npm run {script}" if pm == "npm" else f"{pm} {script}"


def _extract_script_port(script: str) -> Optional[int]:
    """package.json betiginden sabit portu (PORT=N, --port[= ]N, -p[= ]N; 1024..65535) cikarir."""
    if not script or not isinstance(script, str):
        return None
    for m in _SCRIPT_PORT_RE.finditer(script):
        port = int(m.group(1))
        if 1024 <= port <= 65535:
            return port
    return None


_JS_WRAPPER_RE = re.compile(r"(?:^|\s|/|\\)(?:concurrently|npm-run-all|run-p|run-s|turbo|nx)(?:\s|$)")
_NON_DEV_SUBCMD_RE = re.compile(r"\b(?:build|preview|check|lint|test|typecheck|format)\b")
_ELECTRON_DEPS = frozenset(("electron", "electron-vite", "electron-forge", "@electron-forge/cli"))
_WEB_ALT_SCRIPTS = ("dev:web-stack", "dev:web", "dev:server", "dev:api")
_SCRIPT_REDIRECT_RE = re.compile(
    r"^(?:(?:pnpm|yarn)\s+(?:run\s+)?|npm\s+run\s+)([A-Za-z0-9:._-]+)\s*$"
)
_WORKSPACE_TARGET_PATTERNS = (
    re.compile(r"(?:--filter|--workspace)(?:=|\s+)['\"]?([^'\"\s]+)['\"]?"),
    re.compile(r"(?:^|\s)(?:-F|-w)\s+['\"]?([^'\"\s]+)['\"]?"),
    re.compile(r"\byarn\s+workspace\s+['\"]?([^'\"\s]+)['\"]?"),
    re.compile(r"(?:^|\s|['\"])((?:apps|packages)/[A-Za-z0-9_.-]+)(?:$|[\s/'\"])"),
)


def _follow_root_script(scripts: dict, start_key: str = "dev", max_hops: int = 2) -> str:
    """Fix #78: kok scripts icinde en fazla max_hops kademe betik yonlendirmesini dongu korumali izler."""
    cur_key = start_key
    seen: set[str] = set()
    last_cmd = ""
    for _ in range(max_hops + 1):
        if cur_key in seen:
            break
        seen.add(cur_key)
        raw = scripts.get(cur_key)
        if not isinstance(raw, str) or not raw.strip():
            return last_cmd
        last_cmd = raw.strip()
        m = _SCRIPT_REDIRECT_RE.match(last_cmd)
        if m and m.group(1) in scripts:
            cur_key = m.group(1)
            continue
        return last_cmd
    return last_cmd


def _extract_workspace_targets(cmd: str) -> list[str]:
    """Komut dizesinden --filter/-F/--workspace/-w veya apps/<ad> / packages/<ad> hedeflerini cikarir."""
    if not cmd:
        return []
    targets: list[str] = []
    for pat in _WORKSPACE_TARGET_PATTERNS:
        for m in pat.finditer(cmd):
            t = m.group(1).strip().rstrip(".")
            if t.startswith("./"):
                t = t[2:]
            if t and t not in targets:
                targets.append(t)
    return targets


def _script_tool(script: str) -> Optional[str]:
    """Betigin cagirdigi ilk arac adi: 'cross-env X=1 next dev' -> 'next'; ortam atamalari ve sarmalayicilar atlanir."""
    for tok in re.split(r"\s+", script.split("&&")[0].strip()):
        if not tok or "=" in tok or tok in ("cross-env", "dotenv", "env", "npx", "pnpm", "exec", "--", "bunx"):
            continue
        return tok.rsplit("/", 1)[-1].lower()
    return None


_ORCHESTRATORS = ("turbo", "nx", "lerna", "concurrently", "npm-run-all", "run-p", "run-s")
_NPM_SCRIPT_CMD = re.compile(r"^(?:PORT=\S+\s+)?npm (?:run ([\w:.-]+)|(start))\b(?: -- (.*))?$")


def _orchestrator_port_env(pkg_path: Path, info: dict) -> dict:
    """Fix #132: betik bir monorepo/paralel calistiriciya (turbo, nx, concurrently ...) gidiyorsa port bayragi eklenmez.

    theopenlane/openlane-ui ve nuxt-modules/mcp-toolkit: 'dev' = 'turbo run dev'; sona eklenen --port turbo'ya gider ve
    "unexpected argument '--port'" ile duser. Bu durumda port yalniz PORT ortam degiskeniyle verilir.
    """
    run = info.get("run_command") or ""
    m = _NPM_SCRIPT_CMD.match(run)
    if not m or not m.group(3):
        return info
    script_name = m.group(1) or m.group(2)
    scripts, _ = _run_scripts(pkg_path)
    if _script_tool(str(scripts.get(script_name) or "")) not in _ORCHESTRATORS:
        return info
    port = info.get("port")
    base = f"npm run {script_name}" if m.group(1) else "npm start"
    note = f"Fix #132: '{script_name}' betiği {_script_tool(str(scripts.get(script_name)))} çağırıyor; port PORT ile verildi"
    return {**info, "run_command": f"PORT={port} {base}" if port else base, "note": info.get("note") or note}


_HTTP_SERVER = re.compile(r"^\s*(?:python3?|py)(?:\s+-\S+)*\s+-m\s+http\.server\b(.*)$")


def _http_server_port(pkg_path: Path, info: dict) -> dict:
    """Fix #141: betik 'python -m http.server' ise port konum argumani olarak verilir.

    unytics/bi-components: serve = 'python -m http.server'; sona eklenen '--port 8315' "unrecognized arguments" ile
    dustu. Betikte zaten bir port sayisi varsa bayrak eklenmez; port kesfi uygulamanin portunu bulur.
    """
    m = _NPM_SCRIPT_CMD.match(info.get("run_command") or "")
    if not m or not m.group(3):
        return info
    script_name = m.group(1) or m.group(2)
    scripts, _ = _run_scripts(pkg_path)
    hs = _HTTP_SERVER.match(str(scripts.get(script_name) or ""))
    if not hs:
        return info
    base = f"npm run {script_name}" if m.group(1) else "npm start"
    if re.search(r"(?<![\w.-])\d{2,5}(?![\w.-])", hs.group(1)):
        return {**info, "run_command": base}
    port = info.get("port")
    note = f"Fix #141: '{script_name}' betiği python -m http.server; port konum argümanı olarak verildi"
    return {**info, "run_command": f"{base} -- {port}" if port else base, "note": info.get("note") or note}


_RUN_SCRIPTS = ("dev", "start", "serve")
_APP_DIR_PREF = ("web", "app", "frontend", "front", "client", "site", "www", "website", "server", "api", "backend")
_NON_APP_HINTS = ("sdk", "lib", "shared", "common", "utils", "util", "types", "config", "eslint", "tsconfig", "ui",
                  "components", "core", "docs", "example", "examples", "test", "e2e", "storybook", "cli", "plugin")
_NON_APP_PATH = {"node_modules", ".git", "example", "examples", "docs", "doc", "test", "tests", "e2e", "fixtures",
                 "fixture", "template", "templates", "playground", "playgrounds", "sandbox", "demo", "demos", "bench"}
_WEB_DEPS = ("next", "vite", "react-scripts", "nuxt", "@sveltejs/kit", "astro", "express", "fastify", "@nestjs/core",
             "koa", "@angular/core", "@remix-run/dev", "gatsby", "hono")


def _run_scripts(pkg: Path) -> tuple[dict, dict]:
    try:
        data = json.loads(read_text_any(pkg))
    except (OSError, ValueError, TypeError):
        return {}, {}
    if not isinstance(data, dict):
        return {}, {}
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    deps: dict = {}
    for key in ("dependencies", "devDependencies"):
        if isinstance(data.get(key), dict):
            deps.update(data[key])
    return scripts, deps


def workspace_app_package(repo_dir: Path) -> Optional[Path]:
    """Fix #121: kok package.json'da dev/start/serve yoksa monorepo icindeki uygulama paketini secer.

    pnpm/npm workspace kokleri cogu zaman yalniz bicimlendirme/denetim betikleri tasir; 'pnpm run dev' kokte
    'Missing script' verir. Aday: workspace paketleri ve yaygin uygulama klasorleri. Calistirma betigi olmayan
    ve kutuphane gorunumlu paketler elenir; klasor adi tercihi ve web catisi bagimliligi puanlanir.
    """
    root_scripts, _ = _run_scripts(repo_dir / "package.json")
    if any(k in root_scripts for k in _RUN_SCRIPTS) and not _root_delegates_to_cli(repo_dir, root_scripts):
        return None
    cands = list(_workspace_package_jsons(repo_dir))
    for sub in _APP_DIR_PREF:
        pkg = repo_dir / sub / "package.json"
        if pkg.is_file() and pkg not in cands:
            cands.append(pkg)
    best: Optional[tuple[tuple, Path]] = None
    for pkg in cands:
        scripts, deps = _run_scripts(pkg)
        if not any(k in scripts for k in _RUN_SCRIPTS):
            continue
        rel_parts = [x.lower() for x in pkg.relative_to(repo_dir).parts[:-1]]
        if any(x in _NON_APP_PATH for x in rel_parts):
            continue
        name = pkg.parent.name.lower()
        if any(h == name or name.startswith(h + "-") or name.endswith("-" + h) for h in _NON_APP_HINTS):
            continue
        pref = _APP_DIR_PREF.index(name) if name in _APP_DIR_PREF else len(_APP_DIR_PREF)
        web = 0 if any(d in deps for d in _WEB_DEPS) else 1
        key = (web, pref, len(pkg.relative_to(repo_dir).parts), pkg.parent.as_posix())
        if best is None or key < best[0]:
            best = (key, pkg)
    return best[1] if best else None


_FILTER_TARGET = re.compile(r"^(?:pnpm\s+(?:--filter|-F)[\s=]+|npm\s+(?:run\s+\S+\s+)?(?:-w|--workspace)[\s=]+"
                            r"|yarn\s+workspace\s+)(\S+)")


def _root_delegates_to_cli(repo_dir: Path, root_scripts: dict) -> bool:
    """Fix #137: kokteki her calistirma betigi bir CLI/kutuphane workspace paketine yonleniyorsa kok betigi sayilmaz.

    HoangNguyen0403/agent-skills-standard: dev = 'pnpm --filter ./cli dev' (bin alanli CLI, 'unknown option --port');
    asil web uygulamasi website/ (Next).
    """
    found = False
    for key in _RUN_SCRIPTS:
        body = str(root_scripts.get(key) or "")
        if not body:
            continue
        m = _FILTER_TARGET.match(body.strip())
        if not m:
            return False
        target = m.group(1).strip("'\"")
        pkg = (repo_dir / target / "package.json") if target.startswith(".") else next(
            (p for p in _workspace_package_jsons(repo_dir) if _pkg_name(p) == target), None)
        if pkg is None or not pkg.is_file() or not _is_cli_package(pkg):
            return False
        found = True
    return found


def _pkg_name(pkg: Path) -> str:
    try:
        data = json.loads(read_text_any(pkg))
    except (OSError, ValueError, TypeError):
        return ""
    return str(data.get("name") or "") if isinstance(data, dict) else ""


def _is_cli_package(pkg: Path) -> bool:
    """bin alani olan ve calisma zamani (dependencies) web catisi bagimliligi olmayan paket; derleyici vite devDep sayilmaz."""
    try:
        data = json.loads(read_text_any(pkg))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    deps = data.get("dependencies") if isinstance(data.get("dependencies"), dict) else {}
    return bool(data.get("bin")) and not any(d in deps for d in _WEB_DEPS)


def _workspace_package_jsons(repo_dir: Path) -> list[Path]:
    """pnpm-workspace.yaml, package.json workspaces ve apps/*/packages/* altindaki package.json'lari toplar."""
    patterns: list[str] = ["apps/*", "packages/*"]
    ws_yaml = repo_dir / "pnpm-workspace.yaml"
    if ws_yaml.is_file():
        in_pkgs = False
        for raw in read_text_any(ws_yaml).splitlines():
            line = raw.split("#", 1)[0].rstrip()
            stripped = line.strip()
            if not stripped:
                continue
            if re.match(r"^[A-Za-z_][\w-]*\s*:", stripped):
                in_pkgs = stripped.startswith("packages:")
                continue
            if in_pkgs and stripped.startswith("-"):
                pat = stripped[1:].strip().strip("'\"").rstrip("/")
                if pat and not pat.startswith("!") and pat not in patterns:
                    patterns.append(pat)
    root_pkg = repo_dir / "package.json"
    if root_pkg.is_file():
        try:
            root_data = json.loads(read_text_any(root_pkg))
        except (OSError, ValueError, TypeError):
            root_data = {}
        if isinstance(root_data, dict):
            ws = root_data.get("workspaces")
            ws_list = ws if isinstance(ws, list) else (ws.get("packages") if isinstance(ws, dict) else None)
            if isinstance(ws_list, list):
                for item in ws_list:
                    if isinstance(item, str):
                        pat = item.strip().rstrip("/")
                        if pat and not pat.startswith("!") and pat not in patterns:
                            patterns.append(pat)
    found: list[Path] = []
    seen: set[Path] = set()
    for pat in patterns:
        for p in sorted(repo_dir.glob(f"{pat}/package.json")):
            if p.is_file() and p not in seen:
                seen.add(p)
                found.append(p)
    return found


def _resolve_target_package_json(repo_dir: Path, target: str, candidates: list[Path]) -> Optional[Path]:
    """Hedef paket adini veya goreli yolunu workspace package.json dosyasina cozer."""
    direct = repo_dir / target / "package.json"
    if direct.is_file():
        return direct
    for pkg_file in candidates:
        try:
            data = json.loads(read_text_any(pkg_file))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        if data.get("name") == target or pkg_file.parent.name == target:
            return pkg_file
    return None


def _is_electron_package_json(pkg_path: Path) -> bool:
    """Hedef package.json icinde electron / electron-vite / electron-forge bagimliligi veya betigi var mi?"""
    try:
        data = json.loads(read_text_any(pkg_path))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    for section in ("dependencies", "devDependencies"):
        deps = data.get(section)
        if isinstance(deps, dict) and any(
            isinstance(k, str) and (k.lower() in _ELECTRON_DEPS or k.lower().startswith("@electron-forge/"))
            for k in deps
        ):
            return True
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        if "electron" in scripts:
            return True
        if re.search(r"\belectron(?:-vite|-forge)?\b", str(scripts.get("dev") or "")):
            return True
    return False


def _detect_electron_monorepo_target(repo_dir: Path, scripts: dict, candidates: list[Path]) -> Optional[str]:
    """Fix #78: scripts.dev monorepo hedefi Electron masaustu uygulamasi ise hedef adini dondurur."""
    resolved_cmd = _follow_root_script(scripts, "dev", max_hops=2)
    targets = _extract_workspace_targets(resolved_cmd)
    if not targets:
        return None
    for target in targets:
        pkg = _resolve_target_package_json(repo_dir, target, candidates)
        if pkg is not None and _is_electron_package_json(pkg):
            return target
    return None


def _find_non_electron_web_script(repo_dir: Path, scripts: dict, candidates: list[Path]) -> Optional[str]:
    """Fix #78: kok scripts icinde Electron olmayan web gelistirme betigini (dev:web-stack vb.) secer."""
    for key in _WEB_ALT_SCRIPTS:
        val = scripts.get(key)
        if not isinstance(val, str) or not val.strip():
            continue
        resolved_cmd = _follow_root_script(scripts, key, max_hops=2)
        targets = _extract_workspace_targets(resolved_cmd)
        if any(
            (pkg := _resolve_target_package_json(repo_dir, t, candidates)) is not None
            and _is_electron_package_json(pkg)
            for t in targets
        ):
            continue
        return key
    return None


def _calls_tool_directly(script: str, tool: str) -> bool:
    """Betik sarmalayici degilse ve dogrudan vite/next/astro cagiriyorsa True doner."""
    if not script or _JS_WRAPPER_RE.search(script):
        return False
    return bool(re.search(rf"(?:^|\s|/|\\)(?:npx\s+)?{re.escape(tool)}(?:\s|$)", script))


def _resolve_js_framework_run(scripts: dict, tool: str, default_port: int, host_flag: bool) -> tuple[str, int]:
    """Fix #77: scripts dolu ama 'dev' yoksa hayalet npm run dev yerine start/serve/arac betigini secer."""
    dev_script = str(scripts.get("dev") or "")
    if not scripts or "dev" in scripts:
        base_cmd, script_val, inject_flags = "npm run dev", dev_script, True
    elif "start" in scripts:
        base_cmd = "npm start"
        script_val = str(scripts.get("start") or "")
        inject_flags = _calls_tool_directly(script_val, tool)
    elif "serve" in scripts:
        base_cmd = "npm run serve"
        script_val = str(scripts.get("serve") or "")
        inject_flags = _calls_tool_directly(script_val, tool)
    else:
        matched = next(
            (
                (k, str(v))
                for k, v in scripts.items()
                if isinstance(v, str)
                and not str(k).lower().startswith("build")
                and not _NON_DEV_SUBCMD_RE.search(v)
                and _calls_tool_directly(v, tool)
            ),
            None,
        )
        if matched:
            base_cmd, script_val = f"npm run {matched[0]}", matched[1]
            inject_flags = True
        else:
            base_cmd, script_val, inject_flags = "npm run dev", "", True

    fixed = _extract_script_port(script_val)
    if not inject_flags:
        return base_cmd, fixed or default_port
    if host_flag:
        run_cmd = f"{base_cmd} -- --host 0.0.0.0" if fixed else f"{base_cmd} -- --host 0.0.0.0 --port {default_port}"
    else:
        run_cmd = base_cmd if fixed else f"{base_cmd} -- -p {default_port}"
    return run_cmd, fixed or default_port


class NodeInspectMixin:
    BACKSTAGE_DEFAULT_PORTS = (3000, 7007)
    _extract_script_port = staticmethod(_extract_script_port)

    @staticmethod
    def _yaml_port(text: str, path: tuple, leaf: str = "port") -> Optional[int]:
        """Girintiye dayali satir satir YAML okuma: path altindaki `leaf` (veya URL ise baseUrl portu)."""
        stack = []  # (indent, key)
        for raw in text.splitlines():
            line = raw.split(" #")[0].rstrip()
            m = re.match(r"^(\s*)([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
            if not m or line.lstrip().startswith("#"):
                continue
            indent, key, val = len(m.group(1)), m.group(2), m.group(3).strip().strip("'\"")
            while stack and stack[-1][0] >= indent:
                stack.pop()
            stack.append((indent, key))
            if tuple(k for _, k in stack) == path and val:
                pm = re.search(r":(\d{2,5})(?:/|$)", val) if leaf == "url" else re.fullmatch(r"(\d{2,5})", val)
                if pm:
                    return int(pm.group(1))
        return None

    def _detect_backstage(self, repo_dir: Path) -> Optional[StackInfo]:
        """Backstage: backstage.json ya da @backstage/cli bagimliligi. Sabit portlar app-config.yaml'dan okunur."""
        from backend.services.node_pm import detect_package_manager
        pkgs = [repo_dir / "package.json", *sorted(repo_dir.glob("packages/*/package.json"))]
        found = (repo_dir / "backstage.json").exists()
        root_scripts = {}
        for i, pkg in enumerate(pkgs):
            if not pkg.exists():
                continue
            try:
                data = json.loads(read_text_any(pkg))
            except (ValueError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            if i == 0 and isinstance(data.get("scripts"), dict):
                root_scripts = data["scripts"]
            for k in ("dependencies", "devDependencies"):
                if isinstance(data.get(k), dict) and "@backstage/cli" in data[k]:
                    found = True
        if not found:
            return None
        cfg = repo_dir / "app-config.yaml"
        text = read_text_any(cfg) if cfg.exists() else ""
        fe_default, be_default = self.BACKSTAGE_DEFAULT_PORTS
        fe = self._yaml_port(text, ("app", "baseUrl"), "url") or fe_default
        be = (self._yaml_port(text, ("backend", "listen", "port"))
              or self._yaml_port(text, ("backend", "baseUrl"), "url") or be_default)
        pm = detect_package_manager(repo_dir)
        # Fix #87: 'npm dev' gecersiz (npm'in yerlesik dev komutu yok); betik pm'e uygun calistirilir,
        # olmayan betik uydurulmaz.
        script = next((s for s in ("start", "dev") if s in root_scripts), None)
        if script is None:
            script = next((k for k, v in root_scripts.items() if isinstance(v, str) and re.search(
                r"backstage-cli\s+(?:repo|package)\s+start", v)), None)
        run = _pm_script_cmd(pm, script) if script else None
        note = f"Backstage sabit {fe}/{be} portlarini kullanir (frontend {fe}, backend {be}); --port verilmez."
        detected = ["package.json"] + (["app-config.yaml"] if cfg.exists() else [])
        if run is None:
            missing = "Fix #87: Backstage kök package.json içinde start/dev betiği yok; çalıştırma komutu üretilmedi"
            note = f"{note} {missing}"
            detected.append(missing)
        svc = {"id": "backstage", "role": "frontend", "name": "Backstage (app + backend)", "framework": "backstage",
               "working_dir": ".", "install_command": f"{pm} install", "run_command": run, "port": fe,
               "extra_ports": {"backend": be}, "note": note}
        return StackInfo(framework="backstage", is_standard=True, install_command=svc["install_command"],
                         run_command=run, has_dockerfile=(repo_dir / "Dockerfile").exists(),
                         detected_files=detected, services=[svc], env_vars=[])

    def _inspect_package_json(self, pkg_path: Path, default_port: int) -> dict:
        from backend.services.node_pm import adapt_commands, detect_package_manager
        info = _http_server_port(pkg_path, _orchestrator_port_env(pkg_path, self._inspect_package_json_npm(pkg_path, default_port)))
        return adapt_commands(info, detect_package_manager(pkg_path.parent))

    def _inspect_package_json_npm(self, pkg_path: Path, default_port: int) -> dict:
        """
        Inspects a package.json file to determine whether it is a Frontend or Backend Node service,
        its framework (vite, nextjs, react, vue, express, node), and optimal install/run commands.
        """
        try:
            data = json.loads(pkg_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            data = {}

        scripts = data.get("scripts") or {}
        deps = {}
        if isinstance(data.get("dependencies"), dict):
            deps.update(data["dependencies"])
        if isinstance(data.get("devDependencies"), dict):
            deps.update(data["devDependencies"])

        dep_keys = {k.lower() for k in deps.keys()}
        dev_script = str(scripts.get("dev") or "")
        start_script = str(scripts.get("start") or "")
        serve_script = str(scripts.get("serve") or "")

        if isinstance(scripts, dict) and isinstance(scripts.get("dev"), str):
            candidates = _workspace_package_jsons(pkg_path.parent)
            electron_target = _detect_electron_monorepo_target(pkg_path.parent, scripts, candidates)
            if electron_target is not None:
                alt_script = _find_non_electron_web_script(pkg_path.parent, scripts, candidates)
                if alt_script:
                    return {
                        "role": "backend" if alt_script in ("dev:server", "dev:api") else "frontend",
                        "name": "Web App (Monorepo)",
                        "framework": "node",
                        "install_command": "npm install",
                        "run_command": f"npm run {alt_script}",
                        "port": default_port,
                        "note": f"Fix #78: root dev targets Electron ({electron_target}); selected '{alt_script}'.",
                    }
                return {
                    "role": "desktop",
                    "name": "Desktop App (Electron)",
                    "framework": "desktop",
                    "install_command": None,
                    "run_command": None,
                    "port": None,
                    "note": f"Fix #78: root dev targets Electron ({electron_target}) with no web alternative.",
                }

        is_vite = "vite" in dep_keys or "vite" in dev_script
        is_next = "next" in dep_keys or "next" in dev_script
        # Fix #126: dev betiginin cagirdigi arac bagimlilik listesinden onceliklidir (klinux/gocdnext: vite yalniz
        # vitest icin devDependency, dev = 'next dev'; vite dali Next'e gecersiz --host bayragi veriyordu).
        dev_tool = _script_tool(dev_script)
        if dev_tool == "next":
            is_vite = False
        elif dev_tool == "vite":
            is_next = False
        is_cra = "react-scripts" in dep_keys
        is_vue = "@vue/cli-service" in dep_keys or "vue" in dep_keys
        is_astro = "astro" in dep_keys
        is_express = any(k in dep_keys for k in ("express", "fastify", "@nestjs/core", "koa"))
        is_angular = "@angular/cli" in dep_keys or "@angular/core" in dep_keys

        if is_angular:
            # ng serve ignores $PORT and binds localhost unless told otherwise
            fixed = _extract_script_port(start_script)
            return {
                "role": "frontend",
                "name": "Frontend Client (Angular)",
                "framework": "angular",
                "install_command": "npm install",
                "run_command": "npm start -- --host 0.0.0.0" if fixed else f"npm start -- --host 0.0.0.0 --port {default_port}",
                "port": fixed or default_port,
            }

        if is_vite:
            run_cmd, port = _resolve_js_framework_run(scripts, "vite", default_port, host_flag=True)
            return {
                "role": "frontend",
                "name": "Frontend Client (Vite)",
                "framework": "vite",
                "install_command": "npm install",
                "run_command": run_cmd,
                "port": port,
            }
        if is_next:
            run_cmd, port = _resolve_js_framework_run(scripts, "next", default_port, host_flag=False)
            return {
                "role": "frontend",
                "name": "Frontend Web (Next.js)",
                "framework": "nextjs",
                "install_command": "npm install",
                "run_command": run_cmd,
                "port": port,
            }
        if is_cra:
            fixed = _extract_script_port(start_script)
            return {
                "role": "frontend",
                "name": "Frontend Client (React)",
                "framework": "react",
                "install_command": "npm install",
                "run_command": "npm start" if fixed else f"PORT={default_port} npm start",
                "port": fixed or default_port,
            }
        if is_astro:
            run_cmd, port = _resolve_js_framework_run(scripts, "astro", default_port, host_flag=True)
            return {
                "role": "frontend",
                "name": "Frontend Client (Astro)",
                "framework": "astro",
                "install_command": "npm install",
                "run_command": run_cmd,
                "port": port,
            }
        if is_vue:
            use_dev = "dev" in scripts
            fixed = _extract_script_port(dev_script if use_dev else serve_script)
            base_cmd = "npm run dev" if use_dev else "npm run serve"
            return {
                "role": "frontend",
                "name": "Frontend Client (Vue)",
                "framework": "vue",
                "install_command": "npm install",
                "run_command": base_cmd if fixed else f"{base_cmd} -- --port {default_port}",
                "port": fixed or default_port,
            }
        if is_express and "react" not in dep_keys:
            use_start = "start" in scripts or "dev" not in scripts
            fixed = _extract_script_port(start_script if use_start else dev_script)
            base_cmd = "npm start" if use_start else "npm run dev"
            return {
                "role": "backend",
                "name": "Backend API (Node.js)",
                "framework": "node",
                "install_command": "npm install",
                "run_command": base_cmd if fixed else f"PORT={default_port} {base_cmd}",
                "port": fixed or default_port,
            }

        # Fallback Node package.json
        if "dev" in scripts and "start" not in scripts:
            fixed = _extract_script_port(dev_script)
            run_cmd = "npm run dev" if fixed else f"npm run dev -- --port {default_port}"
        else:
            fixed = _extract_script_port(start_script)
            run_cmd = "npm start" if fixed else f"PORT={default_port} npm start"
        return {
            "role": "frontend" if ("react" in dep_keys or "vite" in dev_script) else "backend",
            "name": "Node.js Service",
            "framework": "node",
            "install_command": "npm install",
            "run_command": run_cmd,
            "port": fixed or default_port,
        }

    def _detect_frontend_subservice(self, repo_dir: Path, fe_port: int) -> Optional[dict]:
        """Checks common frontend subdirectories or root package.json for a frontend tier."""
        for sub in ["frontend", "client", "web", "ui", "ClientApp"]:
            pkg = repo_dir / sub / "package.json"
            if pkg.exists():
                info = self._inspect_package_json(pkg, fe_port)
                info["id"] = "frontend"
                info["role"] = "frontend"
                info["working_dir"] = sub
                return info

        root_pkg = repo_dir / "package.json"
        if root_pkg.exists():
            info = self._inspect_package_json(root_pkg, fe_port)
            info["id"] = "frontend"
            info["role"] = "frontend"
            info["working_dir"] = "."
            return info

        return None
