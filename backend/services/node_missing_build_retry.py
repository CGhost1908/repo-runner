"""Fix #862: uygulama eksik uretim ciktisi icin KENDI derleme komutunu soyleyip ciktiysa o komut bir kez kosulur, baslatma yinelenir.

Kanit (openwaka/openwaka cbbe641, openwaka__openwaka__cbbe641.log:669): `next start` sonrasi `Error: eve production output is missing at
...\\apps\\web\\.output\\server\\index.mjs. Run eve build from ...\\apps\\web before starting Next.js.` (cikis 1, :688).
Kural: hata satiri `Run <arac> build` der; komut yalniz (a) deponun package.json betigi (`<pm> run build`, ya da govdesi aynen `<arac> build`
olan betik) ya da (b) package.json'da bildirilmis arac icin `<pm> exec <arac> build` olur. Alt komut beyaz listedeki betik adidir
(`build`); baska sozcuk, bayrak, yol ya da kabuk isareti kosulmaz. Kosu basina tek deneme; sure ya da bellek sinirina dokunulmaz.
Ayni hata sonrasinda baslatma yine `Exit code: 137` ile bellekten dusebilir (e7d2f80.log:391, kurulum sirasinda); bu bellek ortam
sinirdir, burada artirilmaz.
"""
import json
import os
import re
from pathlib import Path
from typing import Optional

RETRY_KEY = "node_missing_build_retry"
TAIL_LINES = 200
SCRIPTS = ("build",)  # beyaz liste: yalniz bu betik adlari
_PMS = ("npm", "pnpm", "yarn", "bun")
_RUN = re.compile(r"\bRun `?(?:(?P<pm>npm|pnpm|yarn|bun) (?:run )?|(?P<tool>[A-Za-z][\w.-]*) )(?P<sub>[a-z][\w:-]*)`?"
                  r"(?: from (?P<dir>.+?))?(?: before\b|[.`]?\s*$)")
_MISSING = re.compile(r"\b(?:missing|not found|does not exist|no such)\b|\bbefore (?:starting|running|you start)\b", re.IGNORECASE)


def _read(folder: Path) -> dict:
    try:
        data = json.loads((folder / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _under(path: str, root: Path) -> Optional[Path]:
    """Gunlukteki klasor (Windows ya da kapsayici yolu) repo icindeyse karsilik gelen yerel klasor."""
    norm, base = path.strip().strip("`'\"").replace("\\", "/").rstrip("/"), root.resolve().as_posix().rstrip("/")
    if norm.lower().startswith(base.lower() + "/") or norm.lower() == base.lower():
        rel = norm[len(base):].lstrip("/")
    elif norm.startswith("/app/") or norm == "/app":
        rel = norm[len("/app"):].lstrip("/")
    else:
        return None
    if ".." in rel.split("/"):
        return None
    folder = (root / rel).resolve()
    return folder if folder.is_dir() and folder.is_relative_to(root.resolve()) else None


def _declared(data: dict, tool: str) -> bool:
    return any(isinstance(data.get(k), dict) and tool in data[k] for k in ("dependencies", "devDependencies"))


def _argv(pm: str, rel: str, scripts: dict, pm_word: Optional[str], tool: Optional[str], sub: str, data: dict) -> Optional[str]:
    """`<pm> [dizin] run <betik>` ya da `<pm> [dizin] exec <arac> <alt>`; desteklenmeyen birlesimde None."""
    here = rel in ("", ".")
    if pm_word or any(isinstance(v, str) and v.strip() == f"{tool} {sub}" for v in scripts.values()):
        name = sub if pm_word else next(k for k, v in scripts.items() if isinstance(v, str) and v.strip() == f"{tool} {sub}")
        if not isinstance(scripts.get(name), str):
            return None
        tail = ["run", name]
    elif tool and _declared(data, tool):
        tail = ["exec", tool, sub] if pm == "pnpm" else ["exec", "--no-install", "--", tool, sub] if pm == "npm" else \
            ["run", tool, sub] if pm == "yarn" else None
        if tail is None:
            return None
    else:
        return None
    if here:
        return " ".join([pm, *tail])
    flag = {"pnpm": ["-C", rel], "npm": ["--prefix", rel]}.get(pm)
    if flag is None or (tail[0] == "exec" and pm == "npm"):
        return None  # yarn/bun alt klasorde ya da npm exec alt klasorde: kanitsiz, denenmez
    return " ".join([pm, *flag, *tail])


def _start_step(run_command: str) -> str:
    """`<pm> run build && PORT=8301 pnpm start` -> yalniz baslatma adimi (derleme adimlari yinelenmez)."""
    steps = [s.strip() for s in run_command.split("&&")]
    if len(steps) > 1 and all("build" in s for s in steps[:-1]):
        return steps[-1]
    return run_command


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[dict]:
    """Ayni baslatmali servis ya da None; donerse `run[RETRY_KEY]` yazilir (kosu basina bir kez)."""
    cmd = str(svc.get("run_command") or "")
    if run.get(RETRY_KEY) or not cmd or cmd.startswith("docker "):
        return None
    work = (repo_dir / (svc.get("working_dir") or ".")).resolve()
    for line in reversed([str(x) for x in (lines or ())][-TAIL_LINES:]):
        m = _RUN.search(line) if _MISSING.search(line) else None
        if not m or m.group("sub") not in SCRIPTS:
            continue
        folder = _under(m.group("dir"), repo_dir) if m.group("dir") else work
        if folder is None or not (folder / "package.json").is_file():
            return None
        data = _read(folder)
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        from backend.services import node_pm
        pm = node_pm.detect_package_manager(folder)
        if m.group("pm") and m.group("pm") != pm:
            return None
        rel = os.path.relpath(folder, work).replace("\\", "/")
        if rel.startswith(".."):
            return None
        build = _argv(pm, rel, scripts, m.group("pm"), m.group("tool"), m.group("sub"), data)
        if build is None:
            return None
        run[RETRY_KEY] = build
        return {**svc, "install_command": None, "run_command": f"{build} && {_start_step(cmd)}"}
    return None
