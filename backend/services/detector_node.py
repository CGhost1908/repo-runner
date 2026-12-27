"""StackDetector parcasi: package.json inceleme ve frontend alt servisi bulma."""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.node_account_need import needs_external_account
from backend.services.node_nuxt_module import full_build_script, is_turbo_dev_of
from backend.services.node_tool_missing import missing_script_tool
from backend.services.node_tsc_emit import dev_target_after_dependency_build, emits_despite_type_errors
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


_NX_SERVE_SCRIPT_RE = re.compile(r"^(?:npx\s+|pnpx\s+)?nx\s+serve(?P<rest>(?:\s+.*)?)$")
# Fix #286: an optional trailing `-- <flags>` is allowed (Angular-based Nx workspaces get `npm start -- --host 0.0.0.0
# --port N` from the is_angular branch, so #269 never matched analogjs/analog).
_NX_RUN_SCRIPT_RE = re.compile(r"^(?:PORT=\S+\s+)?(?:npm run ([\w:.-]+)|npm (start))(?:\s+--(?:\s.*)?)?\s*$")


def _nx_project_port(pkg_dir: Path, scripts: dict, run_cmd: Optional[str]) -> Optional[int]:
    """Fix #269: `nx serve` (no project, no --port flag) listens on targets.serve.options.port of the Nx default project.

    analogjs/analog: start/dev = 'nx serve', nx.json defaultProject = analog-app, apps/analog-app/project.json
    serve.options.port = 43000 -> health/port target was the detector's default. nx.json defaultProject (or the one
    and only project.json with a serve target) must carry an integer port in 1024..65535; anything ambiguous -> None."""
    m = _NX_RUN_SCRIPT_RE.match((run_cmd or "").strip())
    body = scripts.get((m.group(1) or "start") if m else "")
    nx = _NX_SERVE_SCRIPT_RE.match(body.strip()) if isinstance(body, str) else None
    if not nx or re.search(r"(?:^|\s)(?:--port|-p)\b|PORT=", nx.group("rest") or ""):
        return None
    positional = [t for t in (nx.group("rest") or "").split() if not t.startswith("-")]
    if positional:
        return None  # an explicit project name: resolution is not attempted
    try:
        nx_json = json.loads((pkg_dir / "nx.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None
    if not isinstance(nx_json, dict):
        return None
    found: list[tuple[str, int]] = []  # (project name, serve port) for every project.json with a serve target
    for pj in sorted(pkg_dir.glob("*/*/project.json"))[:300]:
        if "node_modules" in pj.parts:
            continue
        try:
            proj = json.loads(pj.read_text(encoding="utf-8", errors="ignore"))
            serve = proj["targets"]["serve"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        opts = serve.get("options") if isinstance(serve, dict) else None
        port = opts.get("port") if isinstance(opts, dict) else None
        ok = isinstance(port, int) and not isinstance(port, bool) and 1024 <= port <= 65535
        found.append((str(proj.get("name") or pj.parent.name), port if ok else 0))
    default = nx_json.get("defaultProject")
    pick = [f for f in found if f[0] == default] if isinstance(default, str) and default else (found if len(found) == 1 else [])
    return pick[0][1] or None if len(pick) == 1 else None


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


_WATCH_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|&|\|)\s*")
_WATCH_WRAPPERS = {"cross-env", "dotenv", "env", "npx", "pnpm", "exec", "yarn", "bunx", "dlx", "--"}
_WATCH_ALWAYS = {"tsup", "tsdown", "unbuild",  # derleyici/paketleyici; sunucu baslatmaz
                 "node-sass", "sass", "sassc", "lessc", "stylus", "postcss", "tailwindcss"}  # Fix #243: CSS derleyicileri
_WATCH_WITH_FLAG = {"tsc", "rollup", "esbuild", "swc", "babel", "vite-build"}
_WATCH_PREP = {"rimraf", "rm", "del", "del-cli", "shx", "mkdirp", "cpy", "copyfiles", "cp", "echo", "clean"}
_WATCH_SERVES = ("--onsuccess", "--on-success", "--serve", "--servedir")


def _watch_segment_kind(seg: str) -> str:
    """'watch' (sunucusuz derleyici watch), 'prep' (zararsiz hazirlik) ya da 'other'."""
    toks = [t for t in seg.split() if t and not ("=" in t and not t.startswith("-")) and t not in _WATCH_WRAPPERS]
    if not toks:
        return "prep"
    tool = re.sub(r"\.(?:cmd|exe)$", "", toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower())
    rest = [t.strip("\"'").lower() for t in toks[1:]]
    if any(t.split("=")[0] in _WATCH_SERVES for t in rest):
        return "other"
    if tool in _WATCH_PREP:
        return "prep"
    if tool in _WATCH_ALWAYS:
        return "watch"
    has_watch = any(t == "-w" or t.startswith("--watch") for t in rest)
    if tool == "vite":
        sub = next((t for t in rest if not t.startswith("-")), "")
        return "watch" if sub == "build" else "other"
    return "watch" if tool in _WATCH_WITH_FLAG and has_watch else "other"


def _is_watch_build_script(script: str) -> bool:
    """Fix #195: betik yalniz sunucu baslatmayan derleyici/paketleyici watch'u mu (vite build --watch, tsup, tsdown,
    unbuild, rollup -w, tsc -w, esbuild --watch)? Bu betige --host/--port eklemek 'unknown option' ile dusurur
    (otusoa/lism-ui-vue, sveltekit-i18n/lib, vivliostyle/vivliostyle-cli). vite/next/nuxt dev gibi sunuculara dokunmaz."""
    kinds = [_watch_segment_kind(s) for s in _WATCH_SPLIT_RE.split(script or "") if s.strip()]
    return "watch" in kinds and "other" not in kinds


_NOOP_TOOLS = {"echo", "true", "false", ":", "exit"}
_SCRIPT_REF_RE = re.compile(r"^(?:npm\s+run|pnpm\s+run|pnpm|yarn\s+run|yarn)\s+([A-Za-z0-9:._-]+)(?:\s+--\s+.*)?$")


def _is_non_server_script(script: str, scripts: dict, _depth: int = 0) -> bool:
    """Fix #243: betik hicbir sunucu baslatmiyor mu? Yalniz echo/true/exit (`start = echo 'No start script'`), yalniz
    derleyici/paketleyici/CSS-derleyici watch'u (Fix #195 + sass/less/postcss) ya da bunlardan birine `npm run X`
    yonlendirmesi (jgthms/css-reference: start = `npm run develop -- --watch`, develop = node-sass)."""
    body = (script or "").strip()
    if not body:
        return False
    m = _SCRIPT_REF_RE.match(body)
    if m and _depth < 3:
        target = scripts.get(m.group(1))
        return isinstance(target, str) and _is_non_server_script(target, scripts, _depth + 1)
    segs = [x for x in _WATCH_SPLIT_RE.split(body) if x.strip()]
    if segs and all(_watch_segment_tool(x) in _NOOP_TOOLS for x in segs):
        return True
    return _is_watch_build_script(body)


def _watch_segment_tool(seg: str) -> str:
    toks = [t for t in seg.split() if t and not ("=" in t and not t.startswith("-")) and t not in _WATCH_WRAPPERS]
    return re.sub(r"\.(?:cmd|exe)$", "", toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower()) if toks else ""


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
_ENV_PREFIX_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+")
_PM_RUN_RE = re.compile(r"^(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?([\w:.-]+)(?:\s|$)")
_NODE_VALUE_FLAGS = {"-r", "--require", "--import", "--loader", "--watch", "-w", "--ext", "-e", "--env-file",
                     "--max-old-space-size", "--inspect-port", "--delay"}


def _node_entry_file(scripts: dict, script: str, depth: int = 0) -> Optional[str]:
    """Fix #159: betigin (yonlendirmeler dahil) calistirdigi goreli 'node/nodemon <dosya>' girisi; ilk adimda degilse ya da belirsizse None."""
    body = scripts.get(script)
    if not isinstance(body, str) or depth > 3 or f"pre{script}" in scripts:
        return None  # pre<betik> kancasi derleme yapiyor olabilir: komut degismez
    segments = [seg.strip() for seg in body.split("&&")]
    first = _ENV_PREFIX_RE.sub("", segments[0])
    first = re.sub(r"^cross-env\s+", "", first)
    first = _ENV_PREFIX_RE.sub("", first)
    redirect = _PM_RUN_RE.match(first)
    if redirect and redirect.group(1) != "build" and redirect.group(1) in scripts:
        return _node_entry_file(scripts, redirect.group(1), depth + 1) if len(segments) == 1 else None
    tokens = first.split()
    if len(tokens) < 2 or tokens[0] not in ("node", "nodemon") or any(c in first for c in "|;<>`$()"):
        return None
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        if tokens[i] == "--exec" or tokens[i] in ("-x",):
            return None
        i += 2 if tokens[i] in _NODE_VALUE_FLAGS else 1
    if i >= len(tokens):
        return None
    rel = tokens[i]
    while rel.startswith("./"):
        rel = rel[2:]
    if not _SAFE_REL_PATH.match(rel) or ".." in rel.split("/") or not rel.lower().endswith((".js", ".cjs", ".mjs")):
        return None
    return rel


def _with_build_step(pkg_dir: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #159: calistirilan betik pakette olmayan bir .js dosyasini calistiriyor ve 'build' betigi varsa komutun basina derleme eklenir."""
    if not run_cmd or "&&" in run_cmd:
        return run_cmd
    env = _ENV_PREFIX_RE.match(run_cmd)
    rest = run_cmd[env.end():] if env else run_cmd
    m = _PM_RUN_RE.match(rest)
    if not m:
        return run_cmd
    script = m.group(1)
    scripts, _ = _run_scripts(pkg_dir / "package.json")
    if script == "build" or not isinstance(scripts.get("build"), str) or not scripts["build"].strip():
        return run_cmd
    entry = _node_entry_file(scripts, script)
    if not entry:
        return run_cmd
    try:
        target = (pkg_dir / entry).resolve()
        if not target.is_relative_to(pkg_dir.resolve()) or target.exists():
            return run_cmd
    except (OSError, ValueError):
        return run_cmd
    return f"{env.group(0) if env else ''}{pm} run build && {rest}"


_WS_PKG_NAME = re.compile(r"^(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*$")
_PUBLISH_RE = re.compile(r"\b(?:publish|git|gh|changeset|np|semantic-release)\b")
_SOURCE_EXT = (".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte")


def _ws_build_cmd(pm: str, name: str, script: str = "build") -> str:
    return {"npm": f"npm run {script} -w {name}", "yarn": f"yarn workspace {name} run {script}",
            "pnpm": f"pnpm --filter {name} run {script}"}[pm]


def _ws_stub_script(pkg: Path) -> Optional[str]:
    """Fix #215: Nuxt modul paketi (build = `nuxt-module-build build`) ayni zamanda `dev:prepare` icinde
    `nuxt-module-build build --stub` calistiriyorsa 'dev:prepare' (gelistirme kancasi), yoksa None.

    Tam `build` modulun .nuxt/tsconfig.json'una (mcp-toolkit) ve kaynak .ts dil dosyalarina (besidka) ihtiyac duyar;
    `dev:prepare` ikisini de uretir (stub + prepare) ve repo kendi postinstall'inda da bunu calistirir.
    """
    scripts = _ws_json(pkg).get("scripts")
    if not isinstance(scripts, dict):
        return None
    build, prep = scripts.get("build"), scripts.get("dev:prepare")
    if not (isinstance(build, str) and isinstance(prep, str)):
        return None
    if re.search(r"\bnuxt-module-build\s+build\b(?!\s+--stub)", build) and re.search(r"\bnuxt-module-build\s+build\s+--stub\b", prep):
        return "dev:prepare"
    return None


def _ws_json(pkg: Path) -> dict:
    try:
        data = json.loads(read_text_any(pkg))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _ws_entry_paths(data: dict, include_main: bool = True) -> list[str]:
    """Fix #160: main/module ve exports icindeki import/default/require (alt yol anahtarlari dahil) dosya yollari.
    `include_main=False` (Fix #344): yalniz exports yollari."""
    out: list[str] = []
    for key in ("main", "module") if include_main else ():
        if isinstance(data.get(key), str) and data[key].strip():
            out.append(data[key].strip())

    def walk(node: object, depth: int = 0) -> None:
        if isinstance(node, str):
            out.append(node)
        elif isinstance(node, list) and depth < 6:
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict) and depth < 6:
            for k, v in node.items():
                if k.startswith(".") or k in ("import", "default", "require", "node"):
                    walk(v, depth + 1)

    walk(data.get("exports"))
    return [p for p in out if "*" not in p]


def _vite_source_conditions(pkg_dir: Path) -> frozenset:
    """Fix #326: calistirilan paketin vite yapilandirmasinin `resolve.conditions` listesindeki ozel kosullar (`'@kaoto/source'`
    gibi, yalniz `@`/`:` iceren ya da standart olmayan tirnakli adlar); varsayilan kosullar (import, default...) sayilmaz."""
    names: set[str] = set()
    for f in sorted(Path(pkg_dir).glob("vite.config.*")) + sorted(Path(pkg_dir).glob("vitest.config.*")):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for block in re.findall(r"\bconditions\s*:\s*\[([^\]]*)\]", text):
            names.update(re.findall(r"""['"]([^'"\s]+)['"]""", block))
    standard = {"import", "require", "default", "node", "browser", "module", "production", "development", "types", "style"}
    return frozenset(n for n in names if n not in standard)


def _ws_resolves_from_source(data: dict, root: Path, conditions: frozenset) -> bool:
    """Fix #326: `exports['.']` (ya da exports'un kendisi) vite'in zaten kullandigi ozel kosulla, diskte VAR OLAN bir kaynak
    dosyasina gidiyorsa paket derleme istemez (vite kaynaktan cozer)."""
    exports = data.get("exports")
    if not conditions or not isinstance(exports, dict):
        return False
    entry = exports.get(".", exports)
    if not isinstance(entry, dict):
        return False
    for cond in conditions:
        rel = entry.get(cond)
        if isinstance(rel, str) and _SAFE_REL_PATH.match(rel[2:] if rel.startswith("./") else rel) and ".." not in rel.split("/"):
            return (root / rel).is_file()
    return False


def _ws_build_script(scripts: dict) -> Optional[str]:
    """Uye paketin dist'ini ureten betik: `build`, o yoksa `prepack` (Fix #402: pimoludev/ui `@pimolu/themes` yalniz
    build:default/presets/visuals tasir; ucunu birden `prepack` calistirir). prepack yayim araci cagiriyorsa sayilmaz."""
    for name in ("build", "prepack"):
        body = scripts.get(name)
        if isinstance(body, str) and body.strip() and not (name == "prepack" and _PUBLISH_RE.search(body)):
            return name
    return None


def _ws_needs_build(pkg: Path, source_conditions: frozenset = frozenset()) -> Optional[bool]:
    """True: giris diskte yok ve build (ya da prepack) betigi var; False: gerekmez; None: guvensiz yol."""
    data = _ws_json(pkg)
    if _ws_resolves_from_source(data, pkg.parent.resolve(), source_conditions):
        return False
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    root = pkg.parent.resolve()
    missing = False
    # Fix #344: `exports` varsa paketi cozen o'dur (vite/node `main`/`module`'a bakmaz); tum exports hedefleri kaynak
    # olmayan dosyalarsa ve biri diskte yoksa, `module: src/...` gibi bir kaynak alani derleme ihtiyacini gizlemez.
    exp = _ws_entry_paths(data, include_main=False)
    exports_built = bool(exp) and not any(r.lower().endswith(_SOURCE_EXT) for r in exp)
    for rel in (exp if exports_built else _ws_entry_paths(data)):
        rel = rel[2:] if rel.startswith("./") else rel
        if not _SAFE_REL_PATH.match(rel) or ".." in rel.split("/"):
            return None
        if rel.lower().endswith(_SOURCE_EXT):
            return False
        if not (root / rel).exists():
            missing = True
    return bool(missing and _ws_build_script(scripts))


def workspace_protocol_install_root(pkg_dir: Path) -> Optional[tuple[Path, str]]:
    """Fix #164: pkg_dir `workspace:` bagimliligi bildiriyor ama kendi basina kuruluyorsa, kurulumun yapilacagi
    workspace kokunu ve pm'i (pnpm/yarn) dondurur. Kok: pnpm-workspace.yaml ya da `workspaces` alani olan en yakin ust
    klasor; `.git` iceren klasorun (repo koku) disina cikilmaz, `.git` bulunamazsa arama yapilmaz."""
    from backend.services.node_pm import detect_package_manager
    pkg_dir = Path(pkg_dir)
    data = _ws_json(pkg_dir / "package.json")
    specs = [v for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
             for v in (data.get(key) or {}).values() if isinstance(data.get(key), dict)]
    if not any(isinstance(v, str) and v.startswith("workspace:") for v in specs):
        return None
    chain = [pkg_dir, *list(pkg_dir.parents)[:5]]
    if not any((d / ".git").exists() for d in chain):
        return None
    for d in chain:
        if d != pkg_dir and ((d / "pnpm-workspace.yaml").is_file() or _ws_json(d / "package.json").get("workspaces")):
            pm = detect_package_manager(d)
            return (d, pm) if pm in ("pnpm", "yarn") else None
        if (d / ".git").exists():
            return None  # repo kokune ulasildi, kok yok (ya da pkg_dir zaten kok)
    return None


def _ws_root(pkg_dir: Path) -> Optional[Path]:
    for d in [pkg_dir, *list(pkg_dir.parents)[:4]]:
        if (d / "pnpm-workspace.yaml").is_file() or ((d / "package.json").is_file() and _ws_json(d / "package.json").get("workspaces")):
            return d
    return None


_REDIRECT_SCRIPT_RE = re.compile(
    r"^(?:pnpm\s+(?:--filter|-F)[ =]\S+|yarn\s+workspace\s+\S+|npm\s+--workspace[ =]\S+|npm\s+-w\s+\S+)\s+(?:run\s+)?([\w:.-]+)\s*$")


def _redirect_target_build(ws_root: Path, pm: str, root_scripts: dict, start_script: str, target: Path) -> Optional[str]:
    """Fix #217: kok betik `<pm> --filter <paket> <betik>` ile bir uye pakete yonleniyorsa, o betigin ilk adimi olarak
    calistirdigi `node <dosya>` giris dosyasi uye pakette yoksa ve uyenin 'build' betigi varsa uyenin derleme komutu.
    Yonlendirme/giris dosyasi/build betigi kesin degilse (pre<betik>, ad dogrulanamiyor, dosya var) None."""
    final = _follow_root_script(root_scripts, start_script)
    m = _REDIRECT_SCRIPT_RE.match(_ENV_PREFIX_RE.sub("", final.strip()))
    if not m:
        return None
    script = m.group(1)
    t_scripts, _ = _run_scripts(target)
    name = _pkg_name(target)
    if not name or not _WS_PKG_NAME.match(name) or script == "build":
        return None
    if not isinstance(t_scripts.get("build"), str) or not t_scripts["build"].strip():
        return None
    entry = _node_entry_file(t_scripts, script)
    if not entry:
        return None
    try:
        file = (target.parent / entry).resolve()
        if not file.is_relative_to(target.parent.resolve()) or file.exists():
            return None
    except (OSError, ValueError):
        return None
    return _ws_build_cmd(pm, name, "build")


def _with_workspace_builds(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #160: calistirilan paketin yerel workspace bagimliliklarindan girisi diskte olmayanlar (build betigi varsa)
    bagimlilik sirasiyla, ad ad derlenir; komutun basina eklenir. Cozulemeyen/guvensiz durumda komut ayni kalir."""
    if not run_cmd or pm not in ("npm", "yarn", "pnpm"):
        return run_cmd
    env = _ENV_PREFIX_RE.match(run_cmd)
    rest = run_cmd[env.end():] if env else run_cmd
    own = f"{pm} run build && "  # Fix #159 oneki: bagimliliklardan sonra calisir, tekrar eklenmez
    if rest.startswith(own):
        rest = rest[len(own):]
    else:
        own = ""
    m = _PM_RUN_RE.match(rest)
    if not m or m.group(1) == "build" or "&&" in rest:
        return run_cmd
    ws_root = _ws_root(pkg_path.parent)
    if ws_root is None:
        return run_cmd
    members = _workspace_package_jsons(ws_root)
    by_name = {n: p for p in members if (n := _pkg_name(p))}
    target = pkg_path
    scripts, _ = _run_scripts(pkg_path)
    ws_targets = _extract_workspace_targets(_follow_root_script(scripts, m.group(1)))
    if ws_targets:  # kok betik baska pakete yonleniyor: cozulemezse komut degismez
        resolved = _resolve_target_package_json(ws_root, ws_targets[0], members)
        if resolved is None:
            return run_cmd
        target = resolved
    src_conds = _vite_source_conditions(target.parent)  # Fix #326
    visited: set[Path] = {target.resolve()}
    order: list[tuple[str, Path]] = []

    def visit(pkg: Path, depth: int = 0) -> None:
        _, deps = _run_scripts(pkg)
        for name, spec in deps.items():
            dep = by_name.get(name)
            if dep is None or dep.resolve() in visited or depth > 20 or (isinstance(spec, str) and spec.startswith("npm:")):
                continue
            visited.add(dep.resolve())
            visit(dep, depth + 1)
            order.append((name, dep))

    visit(target)
    cmds: list[str] = []
    bodies: list[str] = []
    rebuilt = tolerant = False
    for name, dep in order:
        need = _ws_needs_build(dep, src_conds)
        if need is None or (need and not _WS_PKG_NAME.match(name)):
            return run_cmd
        if need:
            stub, dep_scripts = _ws_stub_script(dep), _run_scripts(dep)[0]
            script = stub or _ws_build_script(dep_scripts) or "build"
            cmd = _ws_build_cmd(pm, name, script)
            if emits_despite_type_errors(dep.parent, dep_scripts.get(script)):  # Fix #403
                cmd, tolerant = f"({cmd} || echo WARNING: type errors in {name})", True
            cmds.append(cmd)
            bodies.append(str(dep_scripts.get(script) or ""))
            full = full_build_script(dep.parent) if stub else None
            if full:  # Fix #401: exports derlenmis dist/runtime/*.js istiyor, stub yalniz .ts baglar
                cmds.append(f"({_ws_build_cmd(pm, name, full)} || echo WARNING: {full} failed for {name})")
                rebuilt = True
    if target != pkg_path:  # Fix #217: kok betigin yonlendirdigi hedef paket kendi derlenmemis giris dosyasini calistiriyor
        own_build = _redirect_target_build(ws_root, pm, scripts, m.group(1), target)
        if own_build:
            cmds.append(own_build)
    if not cmds:
        return run_cmd
    from backend.services import tsup_no_dts
    cmds = tsup_no_dts.flagged(pm, m.group(1), cmds, bodies)  # Fix #927
    t_name = _pkg_name(target)
    if rebuilt and pm == "pnpm" and _WS_PKG_NAME.match(t_name) and is_turbo_dev_of(scripts.get(m.group(1)), t_name) \
            and isinstance(_run_scripts(target)[0].get("dev"), str):
        rest = f"pnpm --filter {t_name} run dev"  # Fix #401: turbo `dev:prepare`yi yeniden calistirip stub'a donerdi
    elif tolerant and pm == "pnpm" and t_name and dev_target_after_dependency_build(scripts, m.group(1)) == t_name:
        rest = f"pnpm --filter {t_name} run dev{rest[m.end(1):]}"  # Fix #403: kok betik ayni derlemede yine dururdu
    return f"{env.group(0) if env else ''}{' && '.join(cmds)} && {own}{rest}"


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


_INTEGRATION_DIRS = frozenset({"integration", "integration-test", "integration-tests", "integration_tests", "integrationtests"})


def _hosts_own_libraries_for_tests(pkg: Path, repo_dir: Path, workspace: list[Path]) -> bool:
    """Fix #793 (golevelup/nestjs): `integration/` altindaki yayimlanmayan paket, deponun yayimladigi kitapligi deneyen test
    uygulamasidir. Uc kosul birden: klasor adi, `private`, ve depodaki yayimlanan (private olmayan) bir pakete bagimlilik."""
    if not any(x.lower() in _INTEGRATION_DIRS for x in pkg.relative_to(repo_dir).parts[:-1]):
        return False

    def data(path: Path) -> dict:
        try:
            found = json.loads(read_text_any(path))
        except (OSError, ValueError, TypeError):
            return {}
        return found if isinstance(found, dict) else {}

    if not data(pkg).get("private"):
        return False
    _, deps = _run_scripts(pkg)
    return any(d.get("name") in deps and not d.get("private") and any(d.get(k) for k in ("main", "module", "exports"))
               for d in map(data, workspace) if d.get("name"))


def workspace_app_package(repo_dir: Path, ignore_root_scripts: bool = False) -> Optional[Path]:
    """Fix #121: kok package.json'da dev/start/serve yoksa monorepo icindeki uygulama paketini secer.

    pnpm/npm workspace kokleri cogu zaman yalniz bicimlendirme/denetim betikleri tasir; 'pnpm run dev' kokte
    'Missing script' verir. Aday: workspace paketleri ve yaygin uygulama klasorleri. Calistirma betigi olmayan
    ve kutuphane gorunumlu paketler elenir; klasor adi tercihi ve web catisi bagimliligi puanlanir.
    """
    root_scripts, _ = _run_scripts(repo_dir / "package.json")
    if not ignore_root_scripts and any(k in root_scripts for k in _RUN_SCRIPTS) and not _root_delegates_to_cli(repo_dir, root_scripts):
        return None  # Fix #874: ignore_root_scripts=True kok betik kapsayicida calismiyorsa uye uygulamayi yine de secer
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
        if any(x in _NON_APP_PATH for x in rel_parts) or _hosts_own_libraries_for_tests(pkg, repo_dir, cands):
            continue
        name = pkg.parent.name.lower()
        if any(h == name or name.startswith(h + "-") or name.endswith("-" + h) for h in _NON_APP_HINTS):
            continue
        body = next(scripts[k] for k in _RUN_SCRIPTS if k in scripts)
        if missing_script_tool(pkg, repo_dir, body, _script_tool):  # Fix #400: betigin araci depoda hic kurulmuyor
            continue
        pref = _APP_DIR_PREF.index(name) if name in _APP_DIR_PREF else len(_APP_DIR_PREF)
        web = 0 if any(d in deps for d in _WEB_DEPS) else 1
        account = 1 if needs_external_account(pkg.parent, deps) else 0  # Fix #410/#412: hesap isteyen, esitlikte sona kalir
        key = (web, pref, account, len(pkg.relative_to(repo_dir).parts), pkg.parent.as_posix())
        if best is None or key < best[0]:
            best = (key, pkg)
    return best[1] if best else None


_SUBPKG_SERVER_TOOLS = frozenset({"vite", "next", "nuxt", "nuxi", "astro", "docusaurus", "nest"})  # Fix #400: nest start
_SUBPKG_KINDS = (("playground", ("playground", "playgrounds")),
                 ("example", ("example", "examples", "demo", "demos", "sandbox")),
                 ("docs", ("docs", "doc")))
_RECURSIVE_RUN_RE = re.compile(r"(?:\s|^)(?:-r|--recursive|-ws|--workspaces|--parallel)(?:\s|$)")


_PICKER_RUNNERS = frozenset({"tsx", "ts-node", "node", "bun", "esno", "jiti", "vite-node", "deno"})
_PICKER_FILE_RE = re.compile(r"(?:^|\s)((?!-)[\w./-]+\.[cm]?[jt]s)(?=\s|$)")
_PICKER_LIB_RE = re.compile(
    r"""(?:from\s+|require\(\s*|import\s*\(\s*|import\s+)['"](?:prompts|@clack/prompts|@inquirer/[\w-]+|inquirer|enquirer)['"]""")


def _is_interactive_picker_script(repo_dir: Path, body: str) -> bool:
    """Fix #260: betik, repo icindeki bir calistirici dosyayi (tsx/node/bun ... <dosya>) calistiriyor ve o dosya etkilesimli
    secici kutuphanesi (prompts, @clack/prompts, @inquirer/*, inquirer, enquirer) iceri aktariyor mu? Dosya okunamiyorsa False."""
    seg = re.split(r"&&|\|\||;", body or "")[0].strip()
    if _script_tool(seg) not in _PICKER_RUNNERS:
        return False
    m = _PICKER_FILE_RE.search(seg)
    if not m or ".." in m.group(1).split("/"):
        return False
    try:
        f = (repo_dir / m.group(1)).resolve()
        if not f.is_relative_to(repo_dir.resolve()) or not f.is_file() or f.stat().st_size > 300_000:
            return False
        return bool(_PICKER_LIB_RE.search(read_text_any(f)))
    except (OSError, ValueError):
        return False


def root_has_interactive_picker(repo_dir: Path) -> bool:
    """Fix #260: kokteki dev/start/serve betiklerinden biri etkilesimli secici (TTY ister, secim yapilmazsa 0 ile cikar)."""
    root_scripts, _ = _run_scripts(repo_dir / "package.json")
    return any(_is_interactive_picker_script(repo_dir, _follow_root_script(root_scripts, k)) for k in _RUN_SCRIPTS)


def _root_has_no_server_script(root_scripts: dict, repo_dir: Optional[Path] = None) -> bool:
    """Fix #244: kokteki dev/start/serve betiklerinin hicbiri tek bir sunucu baslatmiyor (yok, echo/derleyici watch'u ya da
    tum workspace'e `-r`/`--workspaces` ile yayilan calistirici)."""
    for key in _RUN_SCRIPTS:
        body = root_scripts.get(key)
        if not isinstance(body, str) or not body.strip():
            continue
        if _is_non_server_script(body, root_scripts) or _RECURSIVE_RUN_RE.search(body):
            continue
        if repo_dir is not None and _is_interactive_picker_script(repo_dir, _follow_root_script(root_scripts, key)):
            continue  # Fix #260: etkilesimli secici sunucu sayilmaz
        return False
    return True


def _subpackage_server_kind(pkg: Path, repo_dir: Path) -> Optional[str]:
    """playground | example | docs: alt paket kendi vite/next/nuxt/astro/docusaurus dev|start betigine sahipse tur, yoksa None."""
    scripts, _ = _run_scripts(pkg)
    rel = [x.lower() for x in pkg.relative_to(repo_dir).parts[:-1]]
    body = ""
    for key in ("dev", "start", "serve"):
        cand = scripts.get(key)
        if isinstance(cand, str) and _script_tool(cand) in _SUBPKG_SERVER_TOOLS and not _NON_DEV_SUBCMD_RE.search(cand):
            body = cand
            break
    if not body:
        return None
    for kind, names in _SUBPKG_KINDS:
        if any(x in names for x in rel) or (kind == "playground" and "playground" in body.lower()):
            return kind
    return None


def alt_subpackage_server(repo_dir: Path) -> Optional[tuple[Path, str]]:
    """Fix #244: kok kutuphane/CLI iken (cagiran bunu dogrular) calistirilabilir TEK alt paket: kendi web sunucu betigi
    (vite/next/nuxt/nuxi/astro/docusaurus dev|start) olan playground, example ya da docs paketi. Oncelik playground >
    example > docs; secilen turde birden cok aday varsa belirsiz sayilir (None). Donus: (package.json, tur)."""
    root_scripts, _ = _run_scripts(repo_dir / "package.json")
    if not _root_has_no_server_script(root_scripts, repo_dir):
        return None
    picker = root_has_interactive_picker(repo_dir)
    cands: list[Path] = list(_workspace_package_jsons(repo_dir))
    for pat in ("playground*/package.json", "playground*/*/package.json", "example*/*/package.json",
                "demo*/*/package.json", "docs/package.json", "doc/package.json"):
        for f in sorted(repo_dir.glob(pat)):
            if f not in cands:
                cands.append(f)
    by_kind: dict[str, list[Path]] = {}
    for pkg in cands:
        if not pkg.is_file() or pkg == repo_dir / "package.json":
            continue
        if any(x in ("node_modules", ".git") for x in pkg.relative_to(repo_dir).parts):
            continue
        kind = _subpackage_server_kind(pkg, repo_dir)
        if kind:
            by_kind.setdefault(kind, []).append(pkg)
    for kind, _names in _SUBPKG_KINDS:
        found = by_kind.get(kind)
        if found:
            if len(found) == 1:
                return found[0], kind
            if picker:  # Fix #260: secici yerine esit adaylar arasindan deterministik (yol sirasi) ilk paket
                return sorted(found, key=lambda p: (len(p.relative_to(repo_dir).parts), p.relative_to(repo_dir).as_posix()))[0], kind
            return None
    return None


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


_LISTEN_RE = re.compile(r"\blisten\s*\(|\bcreateServer\s*\(|\bBun\.serve\s*\(")
_SAFE_REL_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")
# arac -> (gerekli bagimlilik, uygulama girisi olarak sayilan yollar, komut sablonu); {p} = port
_LOCAL_TOOLS = {
    "vite": ("vite", ("index.html",), "npx --no-install vite --host 0.0.0.0 --port {p}"),
    "next": ("next", ("app", "pages", "src/app", "src/pages"), "npx --no-install next dev -p {p}"),
    "astro": ("astro", ("src/pages",), "npx --no-install astro dev --host 0.0.0.0 --port {p}"),
    "ng": ("@angular/cli", ("angular.json",), "npx --no-install ng serve --host 0.0.0.0 --port {p}"),
    "react-scripts": ("react-scripts", ("public/index.html",), "PORT={p} npx --no-install react-scripts start"),
    "vue-cli-service": ("@vue/cli-service", ("public/index.html",),
                        "npx --no-install vue-cli-service serve --host 0.0.0.0 --port {p}"),
}


def _safe_main_file(pkg_dir: Path, main: object) -> Optional[str]:
    """Fix #158: 'main' alani paket klasoru icinde kalan, guvenli karakterli, gercekten var olan .js/.cjs/.mjs dosyasi mi."""
    if not isinstance(main, str):
        return None
    rel = main.strip()
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or not _SAFE_REL_PATH.match(rel) or ".." in rel.split("/") or not rel.lower().endswith((".js", ".cjs", ".mjs")):
        return None
    try:
        target = (pkg_dir / rel).resolve()
        if not target.is_relative_to(pkg_dir.resolve()) or not target.is_file():
            return None
        return rel if _LISTEN_RE.search(read_text_any(target)[:300_000]) else None
    except (OSError, ValueError):
        return None


def _no_script_run(pkg_dir: Path, data: dict, dep_keys: set, tool: Optional[str], port: int) -> tuple[Optional[str], str]:
    """Fix #158: paketin dev/start/serve betigi yokken (sirayla) yerel arac, server.js, gecerli main; hicbiri yoksa (None, neden).

    Yalniz bagimlilik yetmez (kutuphaneler vite'i test icin de tasir): uygulama girisi de gerekir. Arac cagrisi
    'npx --no-install' ile ag uzerinden paket indirmez; adapt_commands pnpm/yarn/bun bicimine cevirir.
    """
    if tool in _LOCAL_TOOLS:
        dep, entries, template = _LOCAL_TOOLS[tool]
        entry = next((e for e in entries if (pkg_dir / e).exists()), None) if dep in dep_keys else None
        if entry:
            return template.format(p=port), (f"Fix #158: package.json'da çalıştırma betiği yok; '{dep}' bağımlılığı ve "
                                             f"uygulama girişi '{entry}' bulundu, yerel araç doğrudan çağrıldı.")
    if (pkg_dir / "server.js").is_file():
        return f"PORT={port} npm start", ""
    main = _safe_main_file(pkg_dir, data.get("main"))
    if main:
        return f"PORT={port} node {main}", (f"Fix #158: package.json'da çalıştırma betiği yok; 'main' dosyası '{main}' "
                                            f"dinleme çağrısı içeriyor, doğrudan çalıştırıldı.")
    return None, ("Fix #158: package.json'da dev/start/serve betiği, yerel araç için uygulama girişi ya da dinleyen "
                  "sunucu dosyası yok; çalıştırma komutu üretilmedi.")


def _resolve_js_framework_run(scripts: dict, tool: str, default_port: int, host_flag: bool,
                              dev_needs_tool: bool = False) -> Optional[tuple[str, int]]:
    """Fix #77: scripts dolu ama 'dev' yoksa start/serve/arac betigini secer. Fix #158: hicbiri yoksa None (npm run dev uydurulmaz)."""
    dev_script = str(scripts.get("dev") or "")
    if "dev" in scripts:
        base_cmd, script_val = "npm run dev", dev_script
        inject_flags = _calls_tool_directly(dev_script, tool) if dev_needs_tool else True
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
        if not matched:
            return None
        base_cmd, script_val = f"npm run {matched[0]}", matched[1]
        inject_flags = True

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
        pm = detect_package_manager(pkg_path.parent)
        info = adapt_commands(info, pm)
        # Fix #159: kendi derlenmemis cikti dosyasini calistiran paket baslatmadan once derlenir
        run = _with_build_step(pkg_path.parent, pm, info.get("run_command"))
        if run != info.get("run_command"):
            info = {**info, "run_command": run,
                    "note": (info.get("note", "") + " Fix #159: çalıştırılan dosya yok; başlatmadan önce 'build' betiği çalışır.").strip()}
        # Fix #160: derlenmemis yerel workspace bagimliliklari (#159 oneki varsa onun oncesine)
        ws_run = _with_workspace_builds(pkg_path, pm, run)
        if ws_run != run:
            info = {**info, "run_command": ws_run,
                    "note": (info.get("note", "") + " Fix #160: derlenmemiş workspace bağımlılıkları başlatmadan önce 'build' ile derlenir.").strip()}
        # Fix #253: oyun alani/ornek paketin kendi adini iceri aktariyorsa kokun hazirlik betigi (dev:prepare > prepack > build)
        from backend.services.node_selfimport import with_self_import_prepare
        self_run = with_self_import_prepare(pkg_path, pm, info.get("run_command"))
        if self_run != info.get("run_command"):
            info = {**info, "run_command": self_run,
                    "note": (info.get("note", "") + " Fix #253/#309: oyun alanı paketin kendi adını içe aktarıyor ya da kök tsconfig üretilmemiş .nuxt/tsconfig.json'a extend ediyor; başlatmadan önce kökün hazırlık betiği çalışır.").strip()}
        # Fix #261: ornek/oyun alani derlenmemis KARDES workspace paketini iceri aktariyorsa kardesin betigi (prepack > build > package)
        from backend.services.node_selfimport import with_sibling_import_prepare
        sib_run = with_sibling_import_prepare(pkg_path, pm, info.get("run_command"))
        if sib_run != info.get("run_command"):
            info = {**info, "run_command": sib_run,
                    "note": (info.get("note", "") + " Fix #261: örnek, derlenmemiş kardeş workspace paketini içe aktarıyor; başlatmadan önce paketin hazırlık betiği çalışır.").strip()}
        # Fix #214: uretilmemis Prisma istemcisi (en basa; derlemeler de istemci tiplerine ihtiyac duyar)
        from backend.services.node_prisma import with_prisma_generate
        prisma_run = with_prisma_generate(pkg_path, pm, info.get("run_command"))
        if prisma_run != info.get("run_command"):
            info = {**info, "run_command": prisma_run,
                    "note": (info.get("note", "") + " Fix #214: Prisma istemcisi üretilmemiş; başlatmadan önce 'prisma generate' çalışır.").strip()}
        # Fix #218: .gitignore'daki uretilmemis cikti dizinine yazan kod uretim betigi (proto:gen vb.)
        from backend.services.node_codegen import with_codegen_script
        gen_run = with_codegen_script(pkg_path, pm, info.get("run_command"))
        if gen_run != info.get("run_command"):
            info = {**info, "run_command": gen_run,
                    "note": (info.get("note", "") + " Fix #218: .gitignore'daki üretilmemiş çıktı dizini için kod üretim betiği başlatmadan önce çalışır.").strip()}
        # Fix #327: yapilandirmanin ice aktardigi, .gitignore'daki uretilmemis JSON dosyasini yazan betik (build:register vb.)
        from backend.services.node_generated_json import with_generated_json_script
        gjson_run = with_generated_json_script(pkg_path, pm, info.get("run_command"))
        if gjson_run != info.get("run_command"):
            info = {**info, "run_command": gjson_run,
                    "note": (info.get("note", "") + " Fix #327: yapılandırma .gitignore'daki üretilmemiş bir JSON dosyasını içe aktarıyor; başlatmadan önce onu yazan betik çalışır.").strip()}
        # Fix #362: `nuxt start` / `next start` uretim derlemesi yoksa `.nuxt/dist` / `.next` hatasiyla duser; deponun kendi derleme betigi once calisir
        from backend.services.node_unbuilt_start import with_unbuilt_start_build
        ub_run = with_unbuilt_start_build(pkg_path, pm, info.get("run_command"))
        if ub_run != info.get("run_command"):
            info = {**info, "run_command": ub_run,
                    "note": (info.get("note", "") + " Fix #362: start betiği üretim derlemesi (.nuxt/dist | .next) istiyor ve yok; başlatmadan önce deponun derleme betiği çalışır.").strip()}
        # Fix #281: vite'in varsayilan acik yerel HTTPS eklentisi (mkcert/basic-ssl) projenin kendi ortam degiskeniyle kapatilir
        from backend.services.node_https_optout import with_https_optout
        https_run = with_https_optout(pkg_path.parent, info.get("run_command"))
        if https_run != info.get("run_command"):
            info = {**info, "run_command": https_run,
                    "note": (info.get("note", "") + " Fix #281: vite yapılandırması yerel HTTPS eklentisini varsayılan açık tutuyor; projenin kendi ortam değişkeniyle düz HTTP verilir.").strip()}
        # Fix #307: betik uygulamaya ozgu `${X_PORT:-N}` okuyorsa arac portu o degiskene de verilir (PORT yetmez)
        from backend.services.node_port_var import with_app_port_var
        pv_run = with_app_port_var(pkg_path.parent, info.get("run_command"), info.get("port"))
        if pv_run != info.get("run_command"):
            info = {**info, "run_command": pv_run,
                    "note": (info.get("note", "") + " Fix #307: betik uygulamaya özgü bir port değişkeni okuyor; araç portu o değişkene de verildi.").strip()}
        return info

    def _inspect_package_json_npm(self, pkg_path: Path, default_port: int) -> dict:
        """
        Inspects a package.json file to determine whether it is a Frontend or Backend Node service,
        its framework (vite, nextjs, react, vue, express, node), and optimal install/run commands.
        """
        try:
            data = json.loads(pkg_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            data = {}
        if not isinstance(data, dict):  # Fix #158: gecerli JSON ama sozluk degil ('[]', '"x"')
            data = {}

        raw_scripts = data.get("scripts")
        scripts = {k: v for k, v in raw_scripts.items() if isinstance(v, str)} if isinstance(raw_scripts, dict) else {}
        # Fix #195: sunucu baslatmayan derleyici watch betikleri (dev/start/serve) calistirma adayi sayilmaz;
        # gercek sunucu betigi kalmazsa komutsuz yola dusulur (kutuphane/CLI ise detector.py out_of_scope yapar).
        all_scripts = dict(scripts)
        scripts = {k: v for k, v in scripts.items()
                   if not (k in ("dev", "start", "serve") and _is_non_server_script(v, all_scripts))}  # Fix #243
        pkg_dir = pkg_path.parent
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

        def no_cmd(tool: Optional[str]) -> tuple[Optional[str], str]:
            return _no_script_run(pkg_dir, data, dep_keys, tool, default_port)

        def finish(base: dict, run_cmd: Optional[str], port: Optional[int], note: str = "") -> dict:
            out = {**base, "run_command": run_cmd, "port": port}
            nx_port = _nx_project_port(pkg_dir, scripts, run_cmd)  # Fix #269
            if nx_port and nx_port != port:
                out["port"] = nx_port
                if run_cmd and run_cmd.startswith(f"PORT={port} "):
                    out["run_command"] = f"PORT={nx_port} " + run_cmd[len(f"PORT={port} "):]
                out["note"] = note or f"Fix #269: nx serve dinleme portu project.json serve.options.port = {nx_port}"
            if note:
                out["note"] = note
            return out

        if is_angular:
            # ng serve ignores $PORT and binds localhost unless told otherwise
            base = {"role": "frontend", "name": "Frontend Client (Angular)", "framework": "angular",
                    "install_command": "npm install"}
            if "start" in scripts:
                fixed = _extract_script_port(start_script)
                return finish(base, "npm start -- --host 0.0.0.0" if fixed else f"npm start -- --host 0.0.0.0 --port {default_port}",
                              fixed or default_port)
            alt = _resolve_js_framework_run(scripts, "ng", default_port, host_flag=True, dev_needs_tool=True)  # Fix #158: start yoksa dev/serve
            if alt:
                return finish(base, alt[0], alt[1])
            cmd, note = no_cmd("ng")
            return finish(base, cmd, default_port, note)

        _BASES = {
            "vite": {"role": "frontend", "name": "Frontend Client (Vite)", "framework": "vite", "install_command": "npm install"},
            "next": {"role": "frontend", "name": "Frontend Web (Next.js)", "framework": "nextjs", "install_command": "npm install"},
            "astro": {"role": "frontend", "name": "Frontend Client (Astro)", "framework": "astro", "install_command": "npm install"},
        }

        def js_tool(tool: str, host_flag: bool) -> dict:
            res = _resolve_js_framework_run(scripts, tool, default_port, host_flag=host_flag)
            if res:
                return finish(_BASES[tool], res[0], res[1])
            cmd, note = no_cmd(tool)
            return finish(_BASES[tool], cmd, default_port, note)

        if is_vite:
            return js_tool("vite", True)
        if is_next:
            return js_tool("next", False)
        if is_cra:
            base = {"role": "frontend", "name": "Frontend Client (React)", "framework": "react", "install_command": "npm install"}
            if "start" in scripts:
                fixed = _extract_script_port(start_script)
                return finish(base, "npm start" if fixed else f"PORT={default_port} npm start", fixed or default_port)
            alt = next((k for k in ("dev", "serve") if k in scripts), None)  # Fix #158
            if alt:
                fixed = _extract_script_port(str(scripts[alt]))
                return finish(base, f"npm run {alt}" if fixed else f"PORT={default_port} npm run {alt}", fixed or default_port)
            cmd, note = no_cmd("react-scripts")
            return finish(base, cmd, default_port, note)
        if is_astro:
            return js_tool("astro", True)
        if is_vue:
            base = {"role": "frontend", "name": "Frontend Client (Vue)", "framework": "vue", "install_command": "npm install"}
            if "dev" in scripts or "serve" in scripts:
                use_dev = "dev" in scripts
                fixed = _extract_script_port(dev_script if use_dev else serve_script)
                base_cmd = "npm run dev" if use_dev else "npm run serve"
                return finish(base, base_cmd if fixed else f"{base_cmd} -- --port {default_port}", fixed or default_port)
            alt = _resolve_js_framework_run(scripts, "vue-cli-service", default_port, host_flag=True)  # Fix #158: start / arac betigi
            if alt:
                return finish(base, alt[0], alt[1])
            cmd, note = no_cmd("vue-cli-service")
            return finish(base, cmd, default_port, note)
        if is_express and "react" not in dep_keys:
            base = {"role": "backend", "name": "Backend API (Node.js)", "framework": "node", "install_command": "npm install"}
            key = next((k for k in ("start", "dev", "serve") if k in scripts), None)
            if key:
                fixed = _extract_script_port(str(scripts[key]))
                base_cmd = {"start": "npm start", "dev": "npm run dev", "serve": "npm run serve"}[key]
                return finish(base, base_cmd if fixed else f"PORT={default_port} {base_cmd}", fixed or default_port)
            cmd, note = no_cmd(None)
            return finish(base, cmd, default_port, note)

        # Fallback Node package.json
        base = {
            "role": "frontend" if ("react" in dep_keys or "vite" in dev_script) else "backend",
            "name": "Node.js Service",
            "framework": "node",
            "install_command": "npm install",
        }
        if "start" in scripts:
            fixed = _extract_script_port(start_script)
            return finish(base, "npm start" if fixed else f"PORT={default_port} npm start", fixed or default_port)
        if "dev" in scripts:
            fixed = _extract_script_port(dev_script)
            return finish(base, "npm run dev" if fixed else f"npm run dev -- --port {default_port}", fixed or default_port)
        if "serve" in scripts:  # Fix #158: start/dev yoksa gercek serve betigi
            fixed = _extract_script_port(serve_script)
            return finish(base, "npm run serve" if fixed else f"PORT={default_port} npm run serve", fixed or default_port)
        cmd, note = no_cmd(None)
        return finish(base, cmd, default_port, note)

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

    @staticmethod
    def _frontend_service_entry(fe_service: Optional[dict], notes: list) -> Optional[dict]:
        """Fix #158: frontend alt servisi komutsuzsa servis eklenmez; nedeni notes'a (kullaniciya gorunen) yazilir."""
        if not fe_service:
            return None
        note = fe_service.get("note")
        if not fe_service.get("run_command"):
            if note and note not in notes:
                notes.append(note)
            return None
        svc = {
            "id": "frontend",
            "role": "frontend",
            "name": fe_service["name"],
            "framework": fe_service["framework"],
            "working_dir": fe_service["working_dir"],
            "install_command": fe_service["install_command"],
            "run_command": fe_service["run_command"],
            "port": fe_service["port"],
            "enabled": True,
        }
        if note:
            svc["note"] = note
        return svc

    @staticmethod
    def _node_library_marker(repo_dir: Path, pkg_path: Path) -> Optional[tuple[str, str]]:
        """Fix #158: komutsuz Node paketinde kutuphane/CLI isareti: (cli|library, neden) ya da None.

        bin -> cli; main/module/exports -> library; workspace kokunde ise calistirilabilir betigi olmayan
        workspace paketlerinden birinde bu isaretler varsa library. Isaret yoksa None (kapsam disina alinmaz).
        """
        def marker(pkg: Path) -> Optional[str]:
            try:
                data = json.loads(read_text_any(pkg))
            except (OSError, ValueError, TypeError):
                return None
            if not isinstance(data, dict):
                return None
            b = data.get("bin")
            if (isinstance(b, str) and b.strip()) or (isinstance(b, dict) and any(isinstance(v, str) and v.strip() for v in b.values())):
                return "bin"
            return next((k for k in ("main", "module", "exports") if data.get(k)), None)

        found = marker(pkg_path)
        where = "package.json"
        if found is None:
            for ws in _workspace_package_jsons(repo_dir):
                found = marker(ws)
                if found:
                    where = ws.relative_to(repo_dir).as_posix()
                    break
        if found is None:
            return None
        return ("cli" if found == "bin" else "library"), f"Fix #158: {where} '{found}' alanı var, çalıştırılacak betik yok"

