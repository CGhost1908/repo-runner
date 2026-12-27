"""Fix #362: `nuxt start` / `next start` serve a production build; when none exists the app's own build script runs first.

Evidence (OpenLightingProject/open-fixture-library, results.jsonl 1540, trial log 196e13f lines 78-86, start_unknown,
574 s): after install and `npm run build:register` (Fix #327) the container ran `npm start` = `nuxt start`
(package.json:16) and died with ` FATAL  No build files found in /app/.nuxt/dist/server. Use either nuxt build ...`.
The repo ships `build:nuxt` = `nuxt build` (package.json:20); `build` itself is a docs/data chain that is not needed to serve.

The rule fires only on a firm signal; otherwise the command stays unchanged:
  * the last step of the command is `<pm> [run] start` and that script body is exactly `nuxt start` or `next start`
    (plain flags only; no chain/pipe/quote characters);
  * the production output is absent on disk (`.nuxt/dist` for nuxt, `.next/BUILD_ID` for next);
  * exactly one candidate build script has the body `<same tool> build` (plain flags only): `build` itself when it is one,
    otherwise the only other script that is; no lifecycle hook (pre/post start, prebuild...) already builds, and the
    command does not already call it.
The build is a required step (`&&`): if it fails the start would fail the same way. Only a command string is produced.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.node_codegen import _BAD_CHARS, _read, _scripts

_PM_OK = ("npm", "yarn", "pnpm")
_START = re.compile(r"^(nuxt|next)\s+start(?:\s+[\w./=:-]+)*$")
_ENV_PREFIX = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+")
_PM_RUN = re.compile(r"^(?:npm|pnpm|yarn)\s+(?:run\s+)?([\w:.-]+)\s*$")
_HOOKS = ("prestart", "poststart", "prebuild", "postbuild", "preinstall", "install", "postinstall", "prepare")
_OUTPUT = {"nuxt": (".nuxt", "dist"), "next": (".next", "BUILD_ID")}


def _is_tool_script(body: object, tool: str, verb: str) -> bool:
    if not isinstance(body, str):
        return False
    body = body.strip()
    return not _BAD_CHARS.search(body) and re.fullmatch(rf"{tool}\s+{verb}(?:\s+[\w./=:-]+)*", body) is not None


def unbuilt_start_build_script(pkg_dir: Path, start_script: str = "start") -> Optional[str]:
    """Name of the single script that builds what `<tool> start` serves, or None when unsure / already built."""
    scripts = _scripts(pkg_dir)
    start = scripts.get(start_script)
    m = _START.match(start.strip()) if isinstance(start, str) and not _BAD_CHARS.search(start) else None
    if not m:
        return None
    tool = m.group(1)
    out_dir, marker = _OUTPUT[tool]
    if (pkg_dir / out_dir / marker).exists():
        return None
    if tool == "nuxt" and re.search(r"\bbuildDir\b", "".join(_read(pkg_dir / f"nuxt.config{e}") for e in (".js", ".ts", ".mjs"))):
        return None  # custom output dir: the absence check above would be wrong
    names = [n for n, b in scripts.items() if isinstance(n, str) and re.fullmatch(r"[\w:.-]+", n)
             and _is_tool_script(b, tool, "build")]
    if "build" in names:
        name = "build"
    elif len(names) == 1:
        name = names[0]
    else:
        return None
    build_call = re.compile(rf"{tool}\s+build\b|(?<![\w:-]){re.escape(name)}(?![\w:-])")
    for hook in _HOOKS:
        body = scripts.get(hook)
        if isinstance(body, str) and hook != name and build_call.search(body):
            return None
    return name


# Fix #405: `[node <sarmalayici>.mjs] pnpm --filter <uye> start|build` -- kok betik isi tek bir uyeye devreder
_DELEGATE = re.compile(r"^((?:node\s+[\w./-]+\.[cm]?js\s+)?pnpm\s+(?:--filter|-F)[\s=]+((?:@[\w.-]+/)?[\w.-]+)\s+(?:run\s+)?)([\w:.-]+)$")


def delegated_start_build_script(root: Path) -> Optional[str]:
    """Fix #405: kok `start` bir uyenin derlenmemis `next|nuxt start`ina devrediyorsa ayni bicimde derleyen kok betik.

    Kanit (openwaka/openwaka): kok `start` = `node scripts/with-root-env.mjs pnpm --filter @waka/web start`, uyede
    `next start`; `build` ayni sarmalayiciyla `... @waka/web build`. #362 yalniz ayni package.json'daki betige bakiyordu.
    """
    scripts = _scripts(root)
    m = _DELEGATE.match(str(scripts.get("start") or "").strip())
    if not m:
        return None
    from backend.services.node_pm import _package_dirs, _read_pkg_json
    dirs = [d for d in _package_dirs(root) if _read_pkg_json(d / "package.json").get("name") == m.group(2)]
    if len(dirs) != 1:
        return None
    inner = unbuilt_start_build_script(dirs[0], m.group(3))
    wanted = [n for n, b in scripts.items() if inner and isinstance(b, str) and re.fullmatch(r"[\w:.-]+", n)
              and (d := _DELEGATE.match(b.strip())) and d.group(1) == m.group(1) and d.group(3) == inner]
    return "build" if "build" in wanted else (wanted[0] if len(wanted) == 1 else None)


def with_unbuilt_start_build(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #362: puts `<pm> run <build>` before a `nuxt start`/`next start` step that has no production build yet."""
    if not run_cmd or pm not in _PM_OK:
        return run_cmd
    head, sep, tail = run_cmd.rpartition(" && ")
    env = _ENV_PREFIX.match(tail)
    rest = tail[env.end():] if env else tail
    m = _PM_RUN.match(rest) or (re.match(r"^(?:npm|pnpm|yarn)\s+(start)\s*$", rest))
    if not m or m.group(1) != "start":
        return run_cmd
    name = unbuilt_start_build_script(pkg_path.parent, "start") or delegated_start_build_script(pkg_path.parent)
    if name is None or re.search(rf"(?<![\w:-]){re.escape(name)}(?![\w:-])", head):
        return run_cmd
    build = f"{pm} run {name}"
    return f"{head}{sep}{build} && {tail}"
