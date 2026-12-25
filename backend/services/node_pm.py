"""Node package-manager selection: honour the repo's lockfile / packageManager field instead of always npm."""
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

WIN_SHIMS = ("npm", "npx", "yarn", "pnpm", "corepack")


def detect_package_manager(pkg_dir: Path) -> str:
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
        declared = str(data.get("packageManager") or "") if isinstance(data, dict) else ""  # Fix #158: sozluk olmayan JSON
    except (OSError, ValueError):
        declared = ""
    for pm in ("pnpm", "yarn", "bun"):
        if declared.startswith(pm + "@"):
            return pm
    # Lockfiles may sit at a monorepo root above the service folder
    for d in (pkg_dir, *pkg_dir.parents[:2]):
        if (d / "pnpm-lock.yaml").exists():
            return "pnpm"
        if (d / "yarn.lock").exists():
            return "yarn"
        if (d / "bun.lockb").exists() or (d / "bun.lock").exists():
            return "bun"
        if (d / "package-lock.json").exists():
            return "npm"
    return _distant_workspace_pm(pkg_dir) or "npm"


def _distant_workspace_pm(pkg_dir: Path) -> str:
    """Fix #407: iki ustten uzaktaki workspace kokunun yoneticisi (Crossmint: `apps/payments/nextjs`, kok 3 ustte).

    npm sanilinca on derleme `npm run build -w <uye>` olur ve pnpm workspace'inde uyeyi bulamaz. Arama repo kokunde
    (`.git`) biter; kok bulunamazsa ya da ara klasor workspace degilse ''.
    """
    chain = list(pkg_dir.parents)[:6]
    root_at = next((i for i, d in enumerate(chain) if (d / ".git").exists()), None)
    if root_at is None or (pkg_dir / ".git").exists():
        return ""
    for d in chain[2:root_at + 1]:
        if (d / "pnpm-workspace.yaml").is_file():
            return "pnpm"
        if _read_pkg_json(d / "package.json").get("workspaces"):
            return detect_package_manager(d)
    return ""


def adapt_commands(info: dict, pm: str) -> dict:
    """Rewrite npm-style install/run commands for pm (pnpm/yarn/bun take script args without '--')."""
    if pm not in ("pnpm", "yarn", "bun"):
        return info

    def conv(cmd):
        if not cmd:
            return cmd
        # Fix #103: only a real `npm` token (not the tail of pnpm/yarn paths, not npx); `npm ci` is kept as-is
        cmd = re.sub(r"(?<![\w@/-])npm (install|start|run )", rf"{pm} \1", cmd)
        # pnpm>=7 forwards a literal '--' to the script: drop it for every script, not only dev/serve
        cmd = re.sub(rf"(\b{re.escape(pm)} (?:run [\w:.-]+|start)) -- ", r"\1 ", cmd)
        # Fix #158: yerel arac cagrisi (ag uzerinden indirmeyen 'npx --no-install <arac>') pm'in exec bicimine cevrilir
        exec_form = {"pnpm": "pnpm exec", "yarn": "yarn run", "bun": "bun run"}[pm]
        return re.sub(r"(?<![\w@/-])npx --no-install (?=[\w@])", exec_form + " ", cmd)

    return {**info, "install_command": conv(info.get("install_command")), "run_command": conv(info.get("run_command"))}


_SHIM_TOOLS = ("pnpm", "yarn")


def corepack_shim_dir(base: Optional[Path] = None) -> Optional[Path]:
    """Fix #123: pnpm/yarn PATH'te yoksa corepack'e yonlenen yerel shim'ler (Repo Runner'a ait klasorde).

    Kok komut corepack ile calisir (resolve_node_cmd) ama betik icindeki ic cagri ('dev': 'pnpm -F ... run dev')
    PATH'te pnpm arar ve 'pnpm is not recognized' ile duser. Sistem genelinde kurulum yapilmaz.
    """
    missing = [t for t in _SHIM_TOOLS if not shutil.which(t)]
    if not missing or not shutil.which("corepack"):
        return None
    d = base or (Path.home() / ".repo-runner" / "shims")
    try:
        d.mkdir(parents=True, exist_ok=True)
        for tool in missing:
            # Windows'ta npm betikleri Git Bash ile de calisir (posix_script_env); bash .cmd'yi bulmaz (usetrmnl/
            # kuroshiro: "/usr/bin/bash: pnpm: command not found"), bu yuzden uzantisiz sh shim'i de yazilir.
            shims = [(d / tool, f'#!/bin/sh\nexec corepack {tool} "$@"\n')]
            if os.name == "nt":
                shims.append((d / f"{tool}.cmd", f"@echo off\r\ncorepack {tool} %*\r\n"))
            for f, body in shims:
                if not f.is_file() or f.read_text(encoding="utf-8") != body:
                    f.write_text(body, encoding="utf-8", newline="")
                    if os.name != "nt":
                        f.chmod(0o755)
    except OSError as exc:
        logger.warning("corepack shim klasoru hazirlanamadi: %s", exc)
        return None
    return d


def with_corepack_shims(env: dict) -> dict:
    """env'in PATH'ine (yoksa) corepack shim klasorunu one ekleyen yeni sozluk dondurur."""
    d = corepack_shim_dir()
    if d is None:
        return env
    path = env.get("PATH", "")
    if str(d) in path.split(os.pathsep):
        return env
    return {**env, "PATH": f"{d}{os.pathsep}{path}" if path else str(d)}


_CHAIN_RUNNER = (
    "import json,os,subprocess,sys\n"
    "for s in json.loads(sys.argv[1]):\n"
    "    alts = s['alt'] if isinstance(s, dict) else [s]\n"  # Fix #277: `(A || B)` grubu = alternatifler
    "    env = {**os.environ, **s['env']} if isinstance(s, dict) and s.get('env') else None\n"  # Fix #330: `KEY=VAL cmd` adimi
    "    for s in alts:\n"
    "        print('[Fix #159] ' + ' '.join(s), flush=True)\n"
    "        rc = 0 if s[0] == 'echo' else subprocess.call(s, env=env)\n"  # echo kabuk yerlesigi, kabuksuz calismaz
    "        if s[0] == 'echo':\n"
    "            print(' '.join(s[1:]), flush=True)\n"
    "        if not rc:\n"
    "            break\n"
    "    if rc:\n"
    "        print('[Fix #159] adim basarisiz (cikis %d): %s' % (rc, ' '.join(s)), flush=True)\n"
    "        sys.exit(rc)\n"
)


def _chain_argv(tokens: list) -> list:
    """`A && B` -> tek argv: Python sarmalayici adimlari sirayla (kabuksuz) calistirir, biri basarisizsa durur."""
    import sys
    steps, cur = [], []
    for t in tokens:
        if t == "&&":
            steps.append(cur)
            cur = []
        else:
            cur.append(t)
    steps.append(cur)
    return [sys.executable, "-c", _CHAIN_RUNNER, json.dumps([_chain_step(s) for s in steps if s])]


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PATCH_FAILED = re.compile(r"Failed to apply patch for package \S+ at path\s+(node_modules/\S+)")


def failed_patch_dirs(output: str, repo_dir: Path) -> list[Path]:
    """patch-package'in yamalayamadigi, repo'nun kendi node_modules'u icindeki paket klasorleri."""
    root = (repo_dir / "node_modules").resolve()
    dirs = [(repo_dir / m).resolve() for m in _PATCH_FAILED.findall(_ANSI.sub("", output))]
    return [d for d in dict.fromkeys(dirs) if root in d.parents]


def bun_copy_backend_tokens(tokens: list, repo_dir: Path) -> list:
    """Fix #332: patch-package kullanan bir repoda `bun install` dosyalari kopyalayarak kurar (`--backend=copyfile`).

    bun Windows'ta paketleri genel onbellekten sabit bagla (hardlink) kurar; postinstall'daki patch-package
    node_modules dosyasini yerinde degistirinca kullanicinin `~/.bun/install/cache` kopyasi da bozulur ve ayni
    paketin ikinci kurulumu "Failed to apply patch" ile duser (Saluana/or3-chat 606dd25.log:62). Baska komutlar,
    zaten `--backend` verilmis ya da yamasiz repolar degismez.
    """
    if len(tokens) < 2 or tokens[0].lower() != "bun" or tokens[1] not in ("install", "i"):
        return tokens
    if any(t == "--backend" or t.startswith("--backend=") for t in tokens):
        return tokens
    uses_patches = any(repo_dir.joinpath("patches").glob("*.patch")) if repo_dir.joinpath("patches").is_dir() else False
    if not uses_patches:
        try:
            uses_patches = "patch-package" in (repo_dir / "package.json").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            uses_patches = False
    return [*tokens, "--backend=copyfile"] if uses_patches else tokens


_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _chain_step(step: list):
    """Fix #277: `(A || B)` grubu kabuksuz calismaz ("(pnpm" bir program degil); alternatifler olarak sarmalayiciya verilir."""
    if len(step) > 2 and step[0].startswith("(") and step[-1].endswith(")") and "||" in step:
        inner = [step[0][1:], *step[1:-1], step[-1][:-1]]
        alts, cur = [], []
        for t in inner:
            if t == "||":
                alts.append(cur)
                cur = []
            else:
                cur.append(t)
        alts.append(cur)
        if all(alts):
            return {"alt": [resolve_node_cmd(a) if a[0] != "echo" else a for a in alts]}
    # Fix #330: zincirin ortasindaki `PORT=8301 pnpm exec ...` adiminin basindaki KEY=VALUE kabuksuz sarmalayicida
    # program adi sayilip [WinError 2] ile dusuyordu (Nerimity/nerimity-server); env'e ayrilir, komut kalani calisir.
    n = 0
    while n < len(step) - 1 and _ENV_ASSIGN.match(step[n]):
        n += 1
    if n:
        env = dict(t.split("=", 1) for t in step[:n])
        return {"alt": [resolve_node_cmd(step[n:])], "env": env}
    return resolve_node_cmd(step)


def resolve_node_cmd(tokens: list) -> list:
    """Make pnpm/yarn runnable without a global install (via corepack) and add Windows .cmd shims."""
    if not tokens:
        return tokens
    if "&&" in tokens:  # Fix #159: "<pm> run build && <baslat>" -- kabuk yok, adimlar sirayla bir Python sarmalayicisinda
        return _chain_argv(tokens)
    out = list(tokens)
    if out[0] in ("pnpm", "yarn") and not shutil.which(out[0]):
        out = ["corepack", *out]
    if os.name == "nt" and out[0].lower() in WIN_SHIMS:
        out[0] = out[0] + ".cmd"
    return out


assert adapt_commands({"install_command": "npm install", "run_command": "npm run dev -- --port 1"}, "pnpm") == \
    {"install_command": "pnpm install", "run_command": "pnpm run dev --port 1"}


NODE_BY_YEAR = {2017: 8, 2018: 10, 2019: 12, 2020: 14, 2021: 16, 2022: 16, 2023: 18, 2024: 20, 2025: 22}
CONTAINERIZE_BEHIND_MAJORS = 8  # natively newer Node than this breaks old toolchains (node-sass, ts-node loaders)


# Fix #209: newest Node major whose prebuilt binding exists, per node-sass release floor (node-sass README
# "Node support policy"). Lookup uses the LOWEST version the declared range allows, so npm resolving anything
# newer inside the range can only support the same Node or newer. Versions below 3.0 are not mapped.
NODE_SASS_MAX_NODE = (
    ((3, 0, 0), 5), ((3, 8, 0), 6), ((4, 0, 0), 6), ((4, 5, 3), 8), ((4, 9, 0), 10), ((4, 10, 0), 11),
    ((4, 12, 0), 12), ((4, 13, 0), 13), ((4, 14, 0), 14), ((5, 0, 0), 15), ((6, 0, 0), 16), ((7, 0, 0), 17),
    ((8, 0, 0), 18), ((9, 0, 0), 20),
)
_NODE_SASS_SPEC = re.compile(r"^\s*[\^~=v]*\s*(\d+)\.(\d+)(?:\.(\d+))?(?:[-+][\w.-]+)?\s*$")


def node_sass_max_node(pkg_dir: Path) -> int | None:
    """Fix #209: highest Node major node-sass in package.json ships a binding for; None if absent/unmapped.

    Only plain exact / ^ / ~ specs are read; ranges (>=, ||, *, latest, git/npm: aliases) stay unmapped.
    """
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        deps = data.get(section)
        spec = deps.get("node-sass") if isinstance(deps, dict) else None
        m = _NODE_SASS_SPEC.match(spec) if isinstance(spec, str) else None
        if m:
            ver = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
            best = None
            for floor, node in NODE_SASS_MAX_NODE:
                if ver >= floor:
                    best = node
            return best
    return None


def node_sass_container_major(pkg_dir: Path, native: int | None) -> int | None:
    """Fix #209: Node major to containerize with when local Node is newer than node-sass supports, else None."""
    top = node_sass_max_node(pkg_dir)
    if top is not None and native is not None and native > top:
        return top
    return None


def docker_node_tag_exists(tag: str) -> bool:
    """Fix #209: read-only `docker manifest inspect node:<tag>` (no pull, no container); any failure -> False."""
    import subprocess
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "manifest", "inspect", f"node:{tag}"], capture_output=True,
                              timeout=30, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def required_node_major(pkg_dir: Path, commit_date: str | None) -> int | None:
    """Node major the project targets: .nvmrc / .node-version / engines.node, else the era of its last commit."""
    import re
    for d in (pkg_dir, *pkg_dir.parents[:2]):
        for name in (".nvmrc", ".node-version"):
            f = d / name
            if f.exists():
                m = re.search(r"(\d+)", f.read_text(encoding="utf-8", errors="ignore"))
                if m:
                    return int(m.group(1))
    try:
        engines = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore")).get("engines") or {}
        m = re.search(r"(\d+)", str(engines.get("node") or ""))
        if m and not str(engines.get("node")).lstrip().startswith(">"):
            return int(m.group(1))
    except (OSError, ValueError, AttributeError):
        pass
    if commit_date:
        year = int(commit_date[:4])
        return NODE_BY_YEAR.get(year, 6 if year < 2017 else None)
    return None


# Fix #224: yalniz katı surum metinleri okunur: 26, 26.14, 26.14.0, 26.x, ^26.14.0, ~26.1.0, =26.0.0, v26.1.0.
# `>=`, `<`, `||`, `-` araligi, `*`, lts/*, latest, node gibi her sey okunamaz sayilir (None).
_STRICT_NODE_SPEC = re.compile(r"^\s*(?:[\^~=]\s*)?v?(\d{1,3})(?:\.(?:\d{1,4}|[xX*])){0,2}\s*$")


def _strict_node_major(text) -> int | None:
    m = _STRICT_NODE_SPEC.match(text) if isinstance(text, str) else None
    return int(m.group(1)) if m else None


def declared_node_major(pkg_dir: Path) -> int | None:
    """Fix #224: bildirilen Node ana surumu, yalniz katı okunabilirse. Kaynaklar sirayla: .nvmrc / .node-version
    (klasor ve en cok iki ust klasor), package.json `engines.node`, `volta.node`. Okunamayan kaynak atlanir."""
    for d in (pkg_dir, *pkg_dir.parents[:2]):
        for name in (".nvmrc", ".node-version"):
            f = d / name
            try:
                lines = f.read_text(encoding="utf-8", errors="ignore").splitlines() if f.is_file() else []
            except OSError:
                lines = []
            first = next((ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")), "")
            major = _strict_node_major(first)
            if major is not None:
                return major
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    engines, volta = data.get("engines"), data.get("volta")
    for spec in (engines.get("node") if isinstance(engines, dict) else None,
                 volta.get("node") if isinstance(volta, dict) else None):
        major = _strict_node_major(spec)
        if major is not None:
            return major
    return None


def _pnpm_range_major(pkg_dir: Path, native: int) -> int | None:
    """Fix #790 (Koimsurai/sora-to-ki `engines.node: ">=26"`, yerel 24): pnpm kendi projesinin araligina uymayan Node'da
    ERR_PNPM_UNSUPPORTED_ENGINE ile durur (npm yalniz uyarir); araligin kabul ettigi ilk yeni ana surum."""
    from backend.services import node_engine_range
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None
    engines = data.get("engines") if isinstance(data, dict) else None
    spec = engines.get("node") if isinstance(engines, dict) else None
    if not isinstance(spec, str) or detect_package_manager(pkg_dir) != "pnpm" or node_engine_range.allows(spec, native):
        return None
    return next((m for m in range(native + 1, native + 7) if node_engine_range.allows(spec, m)), None)


def newer_node_major(pkg_dir: Path, native: int | None) -> int | None:
    """Fix #224: bildirilen Node ana surumu yerel Node'dan YENIYSE o ana surum, aksi halde None.

    iloveitaly/python-starter-template: web/ `engines.node ^26.14.0`, yerel 24.19.0 -> ERR_PNPM_UNSUPPORTED_ENGINE.
    Esit/eski ya da okunamayan bildirimde None: davranis eskisiyle birebir ayni.
    """
    if native is None:
        return None
    major = declared_node_major(pkg_dir)
    if major is None:
        return _pnpm_range_major(pkg_dir, native)
    if major <= native:
        return None
    if engines_range_allows_native(pkg_dir, native):
        return None  # Madde 10ab: engines araligi yerel Node'u karsiliyor; .nvmrc yalniz gelistirici tercihi
    return major


_RANGE_COMPARATOR = re.compile(r"^(>=|<|>)\s*v?(\d{1,3})(?:\.(\d{1,4}|[xX*]))?(?:\.(\d{1,4}|[xX*]))?$")


def engines_range_allows_native(pkg_dir: Path, native: int) -> bool:
    """Madde 10ab: `engines.node` bir ARALIK (>=, >, < karsilastiricilari) ise ve yerel Node ana surumu onu KESIN
    karsiliyorsa True. Surum alt/ust sinirinda belirsizlik (yerel yalniz ana surum bilinir), `||` / `-` / `^` / `~`
    / okunamayan metin ya da engines yoksa False: davranis #224'teki gibi kalir (yerel `^26.14.0` ise False)."""
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return False
    engines = data.get("engines") if isinstance(data, dict) else None
    spec = engines.get("node") if isinstance(engines, dict) else None
    if not isinstance(spec, str) or "||" in spec:
        return False
    parts = re.sub(r"(>=|<|>)\s+", r"\1", spec.strip()).replace(",", " ").split()
    if not parts:
        return False
    for part in parts:
        m = _RANGE_COMPARATOR.match(part)
        if not m:
            return False
        op, bound = m.group(1), int(m.group(2))
        rest = [x for x in (m.group(3), m.group(4)) if x is not None]
        exact_major = all(x in ("0", "x", "X", "*") for x in rest)  # `>=24`, `>=24.0.0`, `<27.x`
        if op == ">=":
            ok = native > bound or (native == bound and exact_major)
        elif op == ">":
            ok = native > bound
        else:  # "<"
            ok = native < bound
        if not ok:
            return False
    return True


def native_node_major() -> int | None:
    import subprocess
    try:
        out = subprocess.run(["node", "--version"], capture_output=True, text=True, check=False).stdout
        return int(out.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError):
        return None


def expand_chained_script(run: str, pkg_json: Path) -> str:
    """`npm run dev -- ARGS` where dev = "a && npm run b": inline the chain so ARGS reach b, not a."""
    import re
    m = re.match(r"^npm run ([\w:.-]+)(?: -- (.*))?$", run)
    if not m or not m.group(2):
        return run
    try:
        body = json.loads(pkg_json.read_text(encoding="utf-8")).get("scripts", {}).get(m.group(1), "")
    except (OSError, ValueError, AttributeError):
        return run
    head, sep, last = body.rpartition("&&")
    if not sep or not re.fullmatch(r"\s*npm run [\w:.-]+\s*", last):
        return run
    return f"{head.strip()} && {last.strip()} -- {m.group(2)}"


def _container_workdir(working_dir) -> str:
    """Fix #104: POSIX path under /app; prefix/suffix removal only (`.storybook`, `web.` kept), `..` rejected."""
    wd = str(working_dir or "").replace("\\", "/")
    while wd.startswith("./"):
        wd = wd[2:]
    wd = wd.rstrip("/")
    if wd == "." or ".." in wd.split("/"):
        return ""
    return wd


_EXACT_NODE = re.compile(r"^\s*[=v]?\s*(\d+\.\d+\.\d+)\s*$")


def node_image_tag(pkg_dir: Path, major: int) -> str:
    """Fix #136: engines.node tam surum ("13.12.0") ise o surumun imaji; yarn v1 engines'i yamaya kadar denetler.

    shamahoque/mern-social: node:13 = 13.14.0, yarn "Expected version 13.12.0" ile durdu.
    """
    try:
        engines = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore")).get("engines") or {}
    except (OSError, ValueError, AttributeError):
        return str(major)
    m = _EXACT_NODE.match(str(engines.get("node") or "")) if isinstance(engines, dict) else None
    if m and int(m.group(1).split(".")[0]) == major:
        return m.group(1)
    return str(major)


# Fix #247: Node 25'ten itibaren resmi node imajlari corepack ile gelmez ("sh: 1: corepack: not found").
COREPACK_REMOVED_MAJOR = 25


def _pnpm_prep(major: int) -> str:
    """Fix #104: official node:<major> images ship npm + yarn but not pnpm."""
    # >=25: corepack kurulur sonra etkinlestirilir (Fix #247) | 16-24: corepack enable | <=10: pnpm@5 | 11-13: pnpm@6 |
    # 14-15: pnpm@7 (newest pnpm that runs on that Node)
    if major >= COREPACK_REMOVED_MAJOR:
        prep = "npm i -g corepack && corepack enable && "
    elif major >= 16:
        prep = "corepack enable && "
    elif major <= 10:
        prep = "npm i -g pnpm@5 && "
    elif major <= 13:
        prep = "npm i -g pnpm@6 && "
    else:
        prep = "npm i -g pnpm@7 && "
    logger.info("node:%s konteynerinde pnpm hazirligi: %s", major, prep.rstrip(" &"))
    return prep


def _yarn_prep(pkg_dir: Path, repo_dir: Path, major: int) -> str:
    """Fix #791: imajin yarn'i yoksa (safe-global/safe-client-gateway 658a627, node:26 -> `sh: 1: yarn: not found`) corepack kurar.

    Eski imajlardaki yarn v1, depodaki yarn'i (`yarnPath`) kendisi calistirir; yarnPath yoksa `packageManager: yarn@2+`
    olan depoda calismayi reddeder, o zaman da corepack gerekir."""
    folders = [d for d in (pkg_dir, *pkg_dir.parents) if d == repo_dir or repo_dir in d.parents]
    yarnrc = next((f.read_text(encoding="utf-8", errors="ignore") for d in folders if (f := d / ".yarnrc.yml").is_file()), "")
    managers = [m.group(1) for d in folders if (f := d / "package.json").is_file()
                and (m := re.search(r'"packageManager"\s*:\s*"yarn@(\d+)', f.read_text(encoding="utf-8", errors="ignore")))]
    committed = re.search(r"^yarnPath\s*:", yarnrc, re.MULTILINE)
    if major >= 16 and managers and int(managers[0]) >= 2 and not committed:
        return _pnpm_prep(major)
    if major >= COREPACK_REMOVED_MAJOR:
        return "(command -v yarn > /dev/null || (npm i -g corepack && corepack enable)) && "
    return ""


_PNPM_ENGINE = re.compile(r"^\s*[\^~=v]*\s*(\d+\.\d+\.\d+)\s*$")


def pnpm_engine_pin(pkg_dir: Path) -> str:
    """Fix #331: engines.pnpm sade bir ^/~/tam surum ve `packageManager` yoksa o surumun alt siniri; aksi halde ''.

    corepack `packageManager` olmadan en yeni pnpm'i indirir; engines.pnpm ana surumu eskiyse pnpm kurulumu
    "Unsupported engine" ile durur (iloveitaly/python-starter-template: ^11.29.0 isteniyor, corepack 12.30.1 verdi).
    """
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict) or data.get("packageManager"):
        return ""
    engines = data.get("engines")
    spec = engines.get("pnpm") if isinstance(engines, dict) else None
    m = _PNPM_ENGINE.match(spec) if isinstance(spec, str) else None
    return m.group(1) if m else ""


def _modules_volume(repo_dir: Path, wd: str, install: str) -> str:
    """Fix #760: node_modules, baglama noktasi yerine anonim Docker biriminde durur (`docker run` secenekleri).

    Olcum (2026-12-25, node:24-alpine, 341 paket klasoru, soguk onbellek): Windows klasorune 165 ve 181 sn, birime 23 ve 24 sn.
    Birim kapsayiciyla birlikte silinir; kullanicinin Windows'taki node_modules'una dokunulmaz. pnpm deposunu proje klasorunun
    diskinde (yine baglama noktasinda) acar; depo birime alinir ki dosyalar baglansin, kopyalanmasin."""
    modules = "/app" + (f"/{wd}" if wd else "") + "/node_modules"
    options = f"-v {modules} "
    folder = repo_dir / wd
    if install.startswith("pnpm") and ((folder / "pnpm-workspace.yaml").is_file() or
                                       not any((p / "pnpm-workspace.yaml").is_file() for p in (repo_dir, *folder.parents)
                                               if p.is_relative_to(repo_dir))):
        options += "".join(f"-e {name}={modules}/.rr-pnpm-store " for name in ("npm_config_store_dir", "pnpm_config_store_dir"))
    return options


_HOST_AWARE = re.compile(r"(?:vite|astro dev|nuxi? dev|ng serve|webpack serve|webpack-dev-server|vue-cli-service serve|next dev)(?:\s[^&|;]*)?")


def _npm_swallows_options(run: str, pkg_json: Path) -> bool:
    """Fix #761: `npm run dev --host 0.0.0.0` secenegi npm'in kendisine verir, betige yalniz `0.0.0.0` ulasir; `--` gerekir.
    Yalniz `--host` taniyan bir gelistirme sunucusunu dogrudan baslatan betikte; otekilerde komut ayni kalir."""
    m = re.fullmatch(r"npm run ([\w:.-]+)", run)
    if not m:
        return False
    try:
        body = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore")).get("scripts", {}).get(m.group(1))
    except (OSError, ValueError, AttributeError):
        return False
    return bool(_HOST_AWARE.fullmatch(str(body or "").strip()))


_LOCAL_RUNNER = re.compile(r"(?:cross-env\s+)?(?:[A-Za-z_]\w*=\S+\s+)*node\s+(?:--[\w-]+(?:=\S+)?\s+)*(\S+\.(?:mjs|cjs|js|mts|ts))")
_PM_DEV = re.compile(r"(?:npm|pnpm|yarn|bun)(?:\s+(?:-C|--dir|--prefix)\s+\"?([^\s\"]+)\"?)?\s+(?:run\s+)?(dev)\b")


def host_flag_unsupported(run: str, pkg_dir: Path, depth: int = 3) -> bool:
    """Fix #798: `dev` betigi deponun kendi `node <dosya>` kosucusuysa ve o dosya `host` kelimesini hic gecirmiyorsa
    kosucu argumanlari uygulamanin komut satiri ayristiricisina oldugu gibi iletir; `--host` eklemek `unknown option`
    ile sunucuyu dusurur (mx-space/core). Konteynerde HOST ortam degiskeni zaten 0.0.0.0'dir. Kok betik baska bir
    paketin `dev` betigine yonleniyorsa (`pnpm -C <dizin> run dev`) en cok 3 adim izlenir. Yalniz bu kesin isaret
    varken True; bilinen dev sunuculari ve okunamayan betikler icin False (davranis ayni kalir)."""
    m = _PM_DEV.search(run)
    if not m or depth <= 0 or (m.group(1) and ".." in Path(m.group(1)).parts):
        return False
    base = (pkg_dir / m.group(1)) if m.group(1) else pkg_dir
    try:
        body = str(json.loads((base / "package.json").read_text(encoding="utf-8", errors="ignore"))
                   .get("scripts", {}).get(m.group(2)) or "").strip()
        runner = _LOCAL_RUNNER.fullmatch(body)
        if not runner:
            return bool(body) and body != run and host_flag_unsupported(body, base, depth - 1)
        if ".." in Path(runner.group(1)).parts:
            return False
        text = (base / runner.group(1)).read_text(encoding="utf-8", errors="ignore")
    except (OSError, ValueError, AttributeError):
        return False
    return "host" not in text.lower()


def npm_peer_retry(install: str) -> str:
    """Fix #774: kapsayicidaki npm kurulumu yalniz ERESOLVE'de bir kez `--legacy-peer-deps` ile yinelenir (yerelde #162).

    npm bu hatada `/root/.npm` altina eresolve-report.txt yazar; ag ya da derleme hatasi yeniden denenmez."""
    if not re.fullmatch(r"npm (?:install|ci|i)(?: --[\w=-]+)*", install) or re.search(r"--(?:legacy-peer-deps|force)\b", install):
        return install
    return (f"({install} || (find /root/.npm -name '*eresolve-report.txt' | grep -q . && "
            f"echo UYARI npm ERESOLVE: --legacy-peer-deps ile bir kez yeniden deneniyor && {install} --legacy-peer-deps))")


def containerize_node_service(svc: dict, repo_dir: Path, major: int, pre: str = "") -> dict:
    """Run install + dev server inside node:<major>; node_modules lives in a volume of the container (Fix #760).

    Fix #225+: `pre` is an optional, caller-built shell prefix (`...; ` style, tool installs inside the container).
    """
    import re
    if not svc.get("run_command"):  # Fix #158: komut yoksa 'npm start' uydurulmaz, konteyner komutu uretilmez
        return dict(svc)
    port = svc["port"]
    wd = _container_workdir(svc.get("working_dir"))
    run = re.sub(r"^(?:[A-Z_]+=\S+\s+)+", "", svc["run_command"])
    install = svc.get("install_command") or "npm install"
    volume = _modules_volume(repo_dir, wd, install)
    build, sep, tail = run.partition(" && ")  # Fix #159: "<pm> run build && <baslat>" -- derleme adimi korunur
    if not (sep and re.fullmatch(r"(?:npm|pnpm|yarn|bun) run build", build)):
        build, tail = "", run
    from backend.services import container_ui_port
    ui = container_ui_port.ui_port(repo_dir / wd, tail, port)  # Fix #559: `dev` = arka uc + vite
    run = expand_chained_script(tail, repo_dir / wd / "package.json")
    if build:
        run = f"{build} && {run}"
    # Fix #104: `{pm} dev` (Fix #87) and `{pm} run dev` both; start/serve untouched
    if (re.search(r"\b(?:run\s+)?dev\b", run) and "--host" not in run and " -H " not in run
            and not host_flag_unsupported(run, repo_dir / wd)):  # Fix #798
        # dev servers bind localhost by default: unreachable through the container port mapping
        separator = " --" if _npm_swallows_options(run, repo_dir / wd / "package.json") else ""  # Fix #761
        run += separator + (" -H 0.0.0.0" if svc.get("framework") == "nextjs" else " --host 0.0.0.0")
    prep = _pnpm_prep(major) if install.startswith("pnpm") or run.startswith("pnpm") else ""
    if prep.startswith(("corepack enable", "npm i -g corepack")) and (pin := pnpm_engine_pin(repo_dir / wd)):
        prep += f"corepack prepare pnpm@{pin} --activate && "  # Fix #331
    if not prep and (install.startswith("yarn") or run.startswith("yarn")):
        prep = _yarn_prep(repo_dir / wd, repo_dir, major)  # Fix #791
    # Fix #259: @nuxt/content v3 + better-sqlite3 yok -> kurulumdan once eklenir (konteyner yolu; yerel yol routes'ta)
    sql = nuxt_content_sqlite_plan(repo_dir / wd, install.split()[0])
    launch = container_ui_port.with_forwarder(run, ui) if ui else run
    if install.startswith("pnpm "):
        # Fix #161: yalniz ERR_PNPM_IGNORED_BUILDS ile dusen pnpm kurulumu bir kez `--config.strict-dep-builds=false`
        # ile yeniden denenir (betik onayi yok); basarili kurulumda komut ayni, cikti kaydi yine yazdirilir.
        flag, log = "--config.strict-dep-builds=false", "/tmp/rr_pm.log"
        # Fix #404: cikti dosyada saklanmaz, akitilir (`tee`): saglik beklemesi kurulumun surdugunu goremeyip kesiyordu.
        # Boru hatti cikis kodunu yutar; basari isaret dosyasiyla tasinir (`sh`de pipefail yok, komutta `$` kullanilmaz).
        ok = "/tmp/rr_pm.ok"
        from backend.services.node_public_mirror import container_retry
        install = (f"(({install} 2>&1 && touch {ok}) | tee {log}; [ -f {ok} ] || "
                   f"(grep -q ERR_PNPM_IGNORED_BUILDS {log} && echo WARN pnpm derleme betiklerini engelledi: {flag} ile "
                   f"bir kez yeniden deneniyor && {install} {flag})"
                   f"{container_retry(install, log, repo_dir / wd, repo_dir)})")  # Fix #658
    from backend.services import node_engine_range
    install = npm_peer_retry(node_engine_range.container_install(install, repo_dir / wd))  # Fix #662, #774
    if sql:
        install = f"({sql['command']} || {sql['fallback']}) && {install}"
    script = (f"{pre}{prep}[ -f node_modules/.rr_linux ] || ({install} && touch node_modules/.rr_linux)"
              f" && {launch}")
    name = "rr_" + re.sub(r"[^a-z0-9]", "", f"{repo_dir.name}{wd}".lower())[:30] + f"_{port}"
    mount = repo_dir.resolve().as_posix()
    from backend.services.node_port_var import app_port_var
    pv = app_port_var(repo_dir / wd, run)  # Fix #307: uygulamaya ozgu `${X_PORT:-N}` degiskeni de konteynere verilir
    pv_env = f"-e {pv}={port} " if pv else ""
    ui_publish = f"-p {ui.host}:{ui.inner} " if ui else ""
    cmd = (f'docker run --rm --name {name} -p {port}:{port} {ui_publish}-e PORT={port} -e HOST=0.0.0.0 {pv_env}{volume}'
           f'-v "{mount}:/app" -w /app/{wd} node:{node_image_tag(repo_dir / wd, major)} sh -c "{script}"')
    extra = {"extra_ports": {**(svc.get("extra_ports") or {}), "ui": ui.host}} if ui else {}
    return {**svc, "framework": f"{svc.get('framework', 'node')}_docker", "install_command": None, "run_command": cmd, **extra}


def posix_script_env() -> dict:
    """Windows: package.json scripts like `FOO=1 astro dev` need a POSIX shell, cmd.exe rejects them.

    pnpm has a built-in shell emulator; npm and yarn v1 honour script-shell, pointed at Git's bash
    (not System32\bash.exe, which is WSL).
    """
    if os.name != "nt":
        return {}
    # pnpm >= 10 reads pnpm_config_*, older pnpm and npm/yarn read npm_config_*
    env = {"npm_config_shell_emulator": "true", "pnpm_config_shell_emulator": "true"}
    git = shutil.which("git")
    # git.exe lives in Git\cmd or Git\mingw64\bin depending on the PATH entry
    roots = Path(git).resolve().parents[:3] if git else []
    bash = next((r / "bin" / "bash.exe" for r in roots if (r / "bin" / "bash.exe").exists()), None)
    if bash:
        env["npm_config_script_shell"] = env["pnpm_config_script_shell"] = str(bash)
    return env


# --- Fix #259: @nuxt/content v3 needs better-sqlite3 (peer dependency, optional) -------------------------------------
# Kanit (Hikarinagi/web, tam trial-log): `apps/consumer/web postinstall: [@nuxt/content] ERROR Nuxt Content requires
# better-sqlite3 module to operate` (`nuxt prepare` kurulum sirasinda cikar). @nuxt/content@3 `dist/module.mjs`:
# `ensurePackageInstalled` TTY yoksa / CI'da sormadan `process.exit(1)` yapar; yerlesik `node:sqlite` yalniz
# `content.experimental.nativeSqlite` (nuxt.config) ile secilir, ortam degiskeni yoktur (module.mjs:3304, 3385).
# Karar: repo yapilandirmasi duzenlenmez; Node >= 22.5 olsa bile `node:sqlite` secilmez, better-sqlite3 eklenir.
_NUXT_CONTENT = "@nuxt/content"
_SQLITE_PKG = "better-sqlite3"
_DEP_KEYS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
_WS_SCAN_LIMIT = 200


def _read_pkg_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _workspace_patterns(root: Path) -> list[str]:
    pats: list[str] = []
    try:
        lines = (root / "pnpm-workspace.yaml").read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        lines = []
    in_pk = False
    for ln in lines:
        if re.match(r"^packages\s*:", ln):
            in_pk = True
            continue
        if in_pk and re.match(r"^\S", ln) and not ln.lstrip().startswith("#"):
            in_pk = False
        m = re.match(r"^\s+-\s*['\"]?([^'\"#\s]+)", ln) if in_pk else None
        if m:
            pats.append(m.group(1))
    ws = _read_pkg_json(root / "package.json").get("workspaces")
    ws = ws.get("packages") if isinstance(ws, dict) else ws
    pats += [p for p in (ws if isinstance(ws, list) else []) if isinstance(p, str)]
    return [p for p in pats if not p.startswith("!") and ".." not in p]


def _package_dirs(root: Path) -> list[Path]:
    dirs, seen = [root], {root.resolve()}
    for pat in _workspace_patterns(root):
        try:
            cands = sorted(root.glob(pat.rstrip("/")))
        except (ValueError, NotImplementedError):  # "./" gecerli uye (kok, zaten listede); pathlib deseni reddeder
            continue
        for cand in cands:
            if len(dirs) >= _WS_SCAN_LIMIT:
                return dirs
            if cand.is_dir() and "node_modules" not in cand.parts and cand.resolve() not in seen:
                seen.add(cand.resolve())
                dirs.append(cand)
    return dirs


def _declared_major(spec) -> int | None:
    m = re.match(r"^\s*(?:[\^~]|>=)?\s*v?(\d+)(?:\.|\s|$)", str(spec or ""))
    return int(m.group(1)) if m else None


def nuxt_content_sqlite_plan(root: Path, pm: str) -> dict | None:
    """@nuxt/content v3 bagimliligi var, better-sqlite3 ne bildirilmis ne kurulu ise eklenecek komut; yoksa None.

    Saf okuma. `root`: kurulumun calisacagi klasor (workspace kok olabilir). Surum 3 ancak acik yazilmis aralikta
    kanitlanir (`^3.x`, `~3`, `3.x`, `>=3`); `latest`/`*`/`workspace:` icin None (davranis eskisiyle ayni)."""
    pm = (pm or "").lower()
    if pm not in ("pnpm", "npm", "yarn", "bun"):
        return None
    pkgs = [_read_pkg_json(d / "package.json") for d in _package_dirs(root)]
    uses_v3 = False
    for data in pkgs:
        for key in _DEP_KEYS:
            deps = data.get(key)
            if isinstance(deps, dict) and _SQLITE_PKG in deps:
                return None
            if isinstance(deps, dict) and key != "peerDependencies" and _declared_major(deps.get(_NUXT_CONTENT)) == 3:
                uses_v3 = True
    if not uses_v3 or (root / "node_modules" / _SQLITE_PKG).exists():
        return None
    workspace = bool(_workspace_patterns(root))
    allow = f" --allow-build={_SQLITE_PKG}" if pm == "pnpm" else ""
    if pm == "pnpm":
        cmd = f"pnpm add{' -w' if workspace else ''} {_SQLITE_PKG}"
    elif pm == "yarn":
        cmd = f"yarn add{' -W' if workspace else ''} {_SQLITE_PKG}"
    elif pm == "bun":
        cmd = f"bun add {_SQLITE_PKG}"
    else:
        cmd = f"npm install {_SQLITE_PKG}"
    return {"package": _SQLITE_PKG, "command": cmd + allow, "fallback": cmd, "workspace": workspace}
