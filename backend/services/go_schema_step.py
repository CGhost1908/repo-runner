"""Fix #917: Go arka ucunun kendi `cmd/migrate` ve `cmd/seed` paketleri, API'den once bir kez, yan servis veritabaninda calisir.

Kanit (opennavo/OpenNavo): #916b `go run ./cmd/api`yi baslatir ama sema yoksa API acilista dusmez (`store.Open` yalniz ping
atar), yalniz istekte 5xx verir. Depo `cmd/migrate` (goose, argumansiz `up`) ve `cmd/seed` (idempotent) paketlerini tasir;
cagrilari `tooling/scripts/tasks/server.mjs` icinde `['run', './cmd/migrate', 'up']` / `['run', './cmd/seed']` yazar ve
Makefile `migrate`/`seed` hedefleri o betige yonlendirir. DB/Redis adresleri yalniz `.env.example` yerel degerleridir.
Kural: (a) API komutu `go run ./cmd/<ad>`; (b) `cmd/migrate/main.go` ayni modulde `package main`; (c) depo bu paketleri KENDI
yazdigi bir cagriyla (Makefile, justfile, README, `tooling`/`scripts` betikleri) cagiriyor; argumanlar o cagridan okunur,
uydurulmaz; (d) ayni paket icin celisen iki cagri yok. Seed yalniz goc de varsa ve goc basariliysa calisir.
Guvenlik: ortamdaki/`.env.example`deki TUM veritabani ve Redis adresleri loopback olmali; portlari docker'in bu kosunun pod'u
icin bildirdigi gercek ana makine portuna cevrilir (Fix #212), pod yayimlamiyorsa adim atlanir. Basarisizlik yalniz uyari yazar.
"""
import re
from pathlib import Path
from typing import NamedTuple, Optional

_RUN = re.compile(r"^\s*(?:\w+=\S*\s+)*go\s+run\s+\./cmd/[\w-]+\s*$")
_PKG_MAIN = re.compile(r"^\s*package\s+main\b", re.MULTILINE)
_NAMES = ("migrate", "seed")
_SHELL = re.compile(r"\bgo\s+run\s+\./cmd/(migrate|seed)((?:[ \t]+[\w:.=-]+)*)[ \t]*(?=$|[;&|)`\"'\\]|\s#)", re.MULTILINE)
_JS = re.compile(r"\[\s*['\"]run['\"]\s*,\s*['\"]\./cmd/(migrate|seed)['\"]((?:\s*,\s*['\"][\w:.=-]+['\"])*)\s*[,\]]")
_JS_ARG = re.compile(r"['\"]([\w:.=-]+)['\"]")
_DOCS = ("Makefile", "makefile", "GNUmakefile", "justfile", "Justfile", "README.md", "readme.md", "Taskfile.yml")
_SCRIPT_DIRS = ("tooling", "scripts", "script", "tools", "build")
_SCRIPT_EXT = (".mjs", ".js", ".cjs", ".ts", ".sh")
_SKIP = {"node_modules", ".git", "vendor", "dist", "build-cache"}
MAX_BYTES = 400_000
MAX_FILES = 300
_URL = re.compile(r"^(?P<head>(?P<scheme>postgres(?:ql)?|rediss?)://(?:[^@/]*@)?)(?P<host>\[[^\]]+\]|[^:/?#]*)"
                  r"(?::(?P<port>\d+))?(?P<rest>[/?#].*)?$", re.I)
_DEFAULT = {"postgres": 5432, "postgresql": 5432, "redis": 6379, "rediss": 6379}
_LOCAL = frozenset({"localhost", "127.0.0.1", "[::1]"})


class Step(NamedTuple):
    command: str
    name: str


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore") if path.is_file() and path.stat().st_size <= MAX_BYTES else ""
    except OSError:
        return ""


def _sources(repo_dir: Path, svc_dir: Path) -> list[Path]:
    roots = list(dict.fromkeys((repo_dir, svc_dir)))
    files = [d / n for d in roots for n in _DOCS]
    seen = 0
    for root in roots:
        for sub in _SCRIPT_DIRS:
            base = root / sub
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if seen >= MAX_FILES:
                    break
                if path.suffix in _SCRIPT_EXT and not any(p in _SKIP for p in path.relative_to(base).parts):
                    files.append(path)
                    seen += 1
    return files


def _calls(repo_dir: Path, svc_dir: Path) -> dict[str, set[tuple[str, ...]]]:
    """{paket: {arguman demetleri}}; yalniz deponun kendi yazdigi `go run ./cmd/<migrate|seed> <arg...>` cagrilari."""
    found: dict[str, set[tuple[str, ...]]] = {}
    for path in _sources(repo_dir, svc_dir):
        text = _text(path)
        if "cmd/" not in text:
            continue
        for m in _SHELL.finditer(text):
            found.setdefault(m.group(1), set()).add(tuple(m.group(2).split()))
        for m in _JS.finditer(text):
            found.setdefault(m.group(1), set()).add(tuple(_JS_ARG.findall(m.group(2))))
    return found


def plan(run_command: Optional[str], repo_dir: Path, svc_dir: Path) -> list[Step]:
    """API'den once sirayla calisacak `go run ./cmd/<ad> <arg>` adimlari; kosullar saglanmiyorsa bos."""
    if not _RUN.match(run_command or ""):
        return []
    if not (svc_dir / "go.mod").is_file():
        return []
    mains = {n for n in _NAMES if _PKG_MAIN.search(_text(svc_dir / "cmd" / n / "main.go"))}
    if "migrate" not in mains:
        return []
    calls = _calls(repo_dir, svc_dir)
    steps = []
    for name in _NAMES:
        if name not in mains or len(calls.get(name, ())) != 1:
            if name == "migrate":
                return []
            continue
        args = next(iter(calls[name]))
        steps.append(Step(" ".join(["go", "run", f"./cmd/{name}", *args]), name))
    return steps


def local_env(svc_dir: Path) -> dict[str, str]:
    """Deponun `.env.example` bos olmayan yerel ornek degerleri (Go `.env.local`i kendisi okur)."""
    from backend.services import sidecars
    return {k: v for k, v in sidecars.read_dotenv(svc_dir / ".env.example").items() if v != ""}


def pinned_env(declared: dict[str, str], published: dict[int, int]) -> Optional[dict[str, str]]:
    """PostgreSQL/Redis adresleri pod'un GERCEK ana makine portuna baglanmis ortam; PostgreSQL adresi yoksa, biri uzaksa ya da
    pod o portu yayimlamiyorsa None."""
    out: dict[str, str] = {}
    for key, val in declared.items():
        m = _URL.match(str(val).strip().strip("\"'"))
        if m is None:
            continue
        port = published.get(_DEFAULT[m.group("scheme").lower()])
        if m.group("host").lower() not in _LOCAL or port is None:
            return None
        out[key] = f"{m.group('head')}127.0.0.1:{port}{m.group('rest') or ''}"
    return out if any(v.lower().startswith("postgres") for v in out.values()) else None
