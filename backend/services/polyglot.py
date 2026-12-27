"""Detection for ecosystems beyond Python / Node / .NET: Rust, Go, Java, Ruby, PHP, Deno, plain Dockerfile.

Strategy per repo:
1. Native toolchain on PATH  -> run with it directly.
2. Toolchain missing         -> run the same commands inside the official toolchain image with the
                                repo bind-mounted ("containerized toolchain"), or build the repo's own
                                Dockerfile when it has one.
"""
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services import (container_node, gradle_library, gradle_modules, maven_build, maven_modules, module_env, php_package, rust_system_libs,
                              sibling_build)
from backend.services.detector import StackInfo
from backend.services.stack_info import REPO_SKIP_DIRS, dockerfile_serves, iter_repo_files, read_text_any

SOURCE_EXTS = {".go", ".rs", ".java", ".kt", ".rb", ".php", ".ts", ".js", ".py", ".yml", ".yaml", ".toml", ".properties", ".env"}
SKIP_DIRS = REPO_SKIP_DIRS | {"test"}
PORT_PATTERN = re.compile(
    r"""(?:listen|bind|addr|address|port|serve|run|EXPOSE)[^\n]{0,40}?[:=\s"'(](\d{4,5})\b""",
    re.IGNORECASE,
)
MAX_SCAN_FILES = 300


def infer_app_port(repo_dir: Path) -> Optional[int]:
    """Port the app listens on when it ignores $PORT: Dockerfile EXPOSE, else most common literal in sources."""
    dockerfile = repo_dir / "Dockerfile"
    if dockerfile.exists():
        text = dockerfile.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"^\s*EXPOSE\s+(\d+)", text, re.M | re.I)
        if m:
            return int(m.group(1))
        # Fix #542: EXPOSE yok ama son CMD/ENTRYPOINT dinlenen adresi yaziyor (datacube-ows: gunicorn -b 0.0.0.0:8000)
        starts = re.split(r"^\s*(?=CMD\b|ENTRYPOINT\b)", text, flags=re.M | re.I)[1:]
        bound = re.search(r"0\.0\.0\.0:(\d{2,5})\b", starts[-1]) if starts else None
        if bound:
            return int(bound.group(1))
        # No EXPOSE: the base image's well-known port (php:*-apache, nginx, httpd -> 80; tomcat -> 8080)
        bases = " ".join(re.findall(r"^\s*FROM\s+(\S+)", text, re.M | re.I)).lower()
        for needle, base_port in (("apache", 80), ("nginx", 80), ("httpd", 80), ("caddy", 80), ("tomcat", 8080)):
            if needle in bases:
                return base_port
    counts: Counter = Counter()
    for f in iter_repo_files(repo_dir, tuple(SOURCE_EXTS), max_files=MAX_SCAN_FILES, skip_dirs=SKIP_DIRS):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:50000]
        except OSError:
            continue
        for m in PORT_PATTERN.finditer(text):
            n = int(m.group(1))
            if 1024 <= n <= 65535 and n not in (3306, 5432, 6379, 27017, 9200, 5672, 11434):
                counts[n] += 1
    return counts.most_common(1)[0][0] if counts else None


def _go_run_prefix(repo_dir: Path, vendor_flag: str) -> str:
    from backend.services.go_ldflags import go_run_prefix
    return go_run_prefix(repo_dir, _go_main_target(repo_dir), vendor_flag)


def _is_go_non_server(low: str) -> bool:
    return any(h in low for h in _GO_NON_SERVER) or any(h in low for h in NON_SERVER_HINTS)


def _go_module_path(repo_dir: Path) -> str:
    """go.mod icindeki module yolunu (veya bos dize) dondurur."""
    gomod = repo_dir / "go.mod"
    if gomod.is_file():
        try:
            mod_text = gomod.read_text(encoding="utf-8", errors="ignore")[:50_000]
        except OSError:
            return ""
        m = re.search(r"^\s*module\s+(.+)$", mod_text, re.M)
        if m:
            mod = m.group(1).split("//", 1)[0].strip().strip('"\'')
            if mod and not any(c.isspace() for c in mod):
                return mod.rstrip("/")
    return ""


def _go_module_short_name(repo_dir: Path) -> str:
    """Fix #72: go.mod module yolunun son parcasini (/vN soneki haric) veya repo klasor adini kucuk harfle dondurur."""
    mod = _go_module_path(repo_dir)
    if mod:
        parts = [p for p in mod.split("/") if p]
        if parts and re.fullmatch(r"v\d+", parts[-1], re.I):
            parts.pop()
        if parts:
            return parts[-1].lower()
    return repo_dir.name.lower()


def _go_main_target(repo_dir: Path) -> str:
    """`go run` hedefi. go.mod varsa aday taramasi (`_go_scan_packages`) kullanilir (Fix #154); go.mod'suz
    (dep/glide) repolar eski davranisi korur."""
    if not (repo_dir / "go.mod").is_file():
        return _go_main_target_legacy(repo_dir)
    pkgs = _go_scan_packages(repo_dir).pkgs
    if "." in pkgs and pkgs["."][1]:  # kokte `package main` var (dosya adi main.go olmak zorunda degil)
        return "."
    mod_path = _go_module_path(repo_dir)
    mod_name = _go_module_short_name(repo_dir)

    def _pick(dirs: list[str]) -> str:
        if len(dirs) > 1:
            def _key(rel: str) -> tuple[int, int, str]:
                name = rel.rsplit("/", 1)[-1]
                low = name.lower()
                mod_tie = 0 if (mod_name and low == mod_name and not _is_go_non_server(low)) else 1
                return (-_go_pkg_score(repo_dir / rel, mod_path), mod_tie, name)

            dirs = sorted(dirs, key=_key)
        return "./" + dirs[0]

    def _depth_ok(rel: str, pattern: str) -> bool:
        parts = rel.split("/")
        return {"cmd/*": len(parts) == 2 and parts[0] == "cmd", "cmd": rel == "cmd", "*": len(parts) == 1}[pattern]

    # 1) eski oncelik: <desen>/main.go (aday klasorlerde main.go adli main dosyasi)
    for pattern in ("cmd/*", "cmd", "*"):
        hits = sorted(r for r, (_app, files) in pkgs.items() if r != "." and "main.go" in files and _depth_ok(r, pattern))
        if hits:
            return _pick(hits)
    # 2) main.go adli dosya yoksa: ayni oncelikle, dosya adi fark etmez; yalniz ornek/arac disi klasorler
    apps = {r: files for r, (app, files) in pkgs.items() if r != "." and app and files}
    for pattern in ("cmd/*", "cmd", "*"):
        hits = sorted(r for r in apps if _depth_ok(r, pattern))
        if hits:
            return _pick(hits)
    deeper = sorted(apps, key=lambda r: (r.count("/"), r))
    if deeper:
        same_depth = [r for r in deeper if r.count("/") == deeper[0].count("/")]
        return _pick(same_depth)
    return "."  # aday yok: `_go_library_reason` repoyu kutuphane sayar; Dockerfile'li repolar eskisi gibi


# Fix #231: `go run` hedef paketinde tek bir sabit dinleme adresi (`r.Run(":9001")`) varsa uygulama $PORT'u yok sayiyordur
# (uozi-tech/cosy: playground/main.go:27 `r.Run(":9001")`, log "Listening and serving HTTP on :9001", eslem 3000'e gidiyordu).
# Yalniz hedef paketin kendi .go dosyalari taranir; birden cok farkli literal varsa hicbiri secilmez.
_GO_LISTEN_LITERAL = re.compile(
    r'\.(?:Run|Start|Listen|ListenAndServe|ListenAndServeTLS)\(\s*(?:"tcp"\s*,\s*)?"(?:0\.0\.0\.0)?:(\d{4,5})"'
    r'|\bhttp\.ListenAndServe(?:TLS)?\(\s*"(?:0\.0\.0\.0)?:(\d{4,5})"'
    r'|\bnet\.Listen\(\s*"tcp"\s*,\s*"(?:0\.0\.0\.0)?:(\d{4,5})"'
)


# Fix #268: modules that read Go runtime internals (linkname / runtime structs) and stop compiling on a newer toolchain.
_GO_RUNTIME_BOUND = re.compile(r"^\s*(?:require\s+)?github\.com/bytedance/sonic(?:/loader)?\s+v", re.MULTILINE)
_GO_DIRECTIVE = re.compile(r"^go\s+(1\.\d+)(?:\.\d+)?\s*(?://.*)?$", re.MULTILINE)


def _go_runtime_image(repo_dir: Path) -> str:
    """Fix #268: `golang:1.X` when go.mod says `go 1.X` AND a runtime-bound module (bytedance/sonic) is required;
    every other Go project keeps `golang:1` (go-eagle/eagle: sonic v1.14.1 vs latest Go -> `undefined: GoMapIterator`)."""
    gomod = repo_dir / "go.mod"
    if not gomod.is_file():
        return "golang:1"
    text = read_text_any(gomod)[:200_000]
    m = _GO_DIRECTIVE.search(text)
    if m and _GO_RUNTIME_BOUND.search(text):
        return f"golang:{m.group(1)}"
    return "golang:1"


# Fix #283: build-log signature of Go runtime internals that the newest toolchain no longer exposes (any module, not only sonic).
GO_RUNTIME_RETRY_KEY = "go_runtime_retry"
_GO_RUNTIME_SIGNATURE = re.compile(
    r"undefined:\s*(?:GoMapIterator\b|runtime\.\w+)"
    r"|invalid reference to runtime\.\w+"
    r"|go:linkname[^\n]*undefined:|undefined:[^\n]*go:linkname")
_GO_DEFAULT_IMAGE = re.compile(r"(?<![\w./-])golang:1(?=\s)")


def go_runtime_signature(lines) -> Optional[str]:
    """First build-log line carrying a Go runtime-internals signature (None when absent)."""
    for line in lines or ():
        if _GO_RUNTIME_SIGNATURE.search(str(line)):
            return str(line).strip()[:200]
    return None


def docker_manifest_exists(image: str) -> bool:
    """Read-only tag check (`docker manifest inspect`); any failure counts as 'tag missing'."""
    try:
        r = subprocess.run(["docker", "manifest", "inspect", image], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def plan_go_runtime_retry(run: dict, lines, svc: dict, repo_dir: Path, manifest_exists=None) -> Optional[tuple[dict, str]]:
    """Fix #283: build failed with a Go runtime-internals signature -> ONE retry on `golang:1.X` (go.mod `go 1.X`).

    Returns (new service, image) and sets `run[GO_RUNTIME_RETRY_KEY]`; otherwise None and nothing changes (no signature,
    no go.mod version, tag missing, already retried, or the command does not use the default `golang:1` image)."""
    cmd = svc.get("run_command") or ""
    if run.get(GO_RUNTIME_RETRY_KEY) or not _GO_DEFAULT_IMAGE.search(cmd) or not go_runtime_signature(lines):
        return None
    gomod = repo_dir / "go.mod"
    m = _GO_DIRECTIVE.search(read_text_any(gomod)[:200_000]) if gomod.is_file() else None
    if not m:
        return None
    image = f"golang:{m.group(1)}"
    if not (manifest_exists or docker_manifest_exists)(image):
        return None
    run[GO_RUNTIME_RETRY_KEY] = image
    return {**svc, "install_command": svc.get("install_command"), "run_command": _GO_DEFAULT_IMAGE.sub(image, cmd, count=1)}, image


# Fix #342: a LOCAL (Windows) cargo app compiled and started but exited non-zero before opening any port. Many Rust apps
# assume Linux paths/signals at runtime (kairos-rs: `Config path './config.json' is outside working directory` after a
# \\?\ canonicalize). The run is retried ONCE in the official rust image, same plan (analyze_polyglot force_container).
# Missing config/credential/database/port-in-use signatures are excluded: they fail the same way in a container.
RUST_LOCAL_EXIT_RETRY_KEY = "rust_local_exit_retry"
_CARGO_RAN = re.compile(r"^\s*Running `")
_CARGO_EXIT = re.compile(r"process didn't exit successfully")
_BACKTRACE_NOTE = re.compile(r"note: run with `RUST_BACKTRACE=")  # her panikte yazilir, eksik girdi degil
# Fix #356: a browser/wasm-only package (Dioxus, Yew, Leptos client) started as a native binary panics with this exact
# message. It is deterministic: the container is the same non-wasm target, so the Fix #342 retry only burns minutes.
_WASM_ONLY_PANIC = re.compile(r"cannot call wasm-bindgen imported functions on non-wasm targets", re.IGNORECASE)
_RUST_EXIT_NEEDS_INPUT = re.compile(
    r"not found|no such file|does not exist|connection refused|database|api[_ -]?key|token|secret|password|"
    r"credential|environment variable|missing|access denied|permission denied|address already in use|"
    r"os error 98|os error 10048|could not compile|usage:", re.IGNORECASE)


def _on_windows() -> bool:
    return os.name == "nt"


def rust_local_exit_signature(lines) -> bool:
    """True when the log shows `Running `...`` then a non-zero exit, and nothing after the run line names missing input."""
    items = [str(x) for x in (lines or ())]
    idx = max((i for i, x in enumerate(items) if _CARGO_RAN.search(x)), default=-1)
    if idx < 0:
        return False
    tail = items[idx + 1:]
    if any(_WASM_ONLY_PANIC.search(x) for x in tail):
        return False
    return any(_CARGO_EXIT.search(x) for x in tail) and not any(
        _RUST_EXIT_NEEDS_INPUT.search(x) for x in tail
        if not _CARGO_EXIT.search(x) and not _BACKTRACE_NOTE.search(x) and "[ERROR]" not in x)


def plan_rust_local_exit_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[dict]:
    """Fix #342: ONE retry of a local cargo run (root working dir, Windows, Docker present) in the rust container.

    Returns the new service and sets `run[RUST_LOCAL_EXIT_RETRY_KEY]`; otherwise None and nothing changes."""
    if (run.get(RUST_LOCAL_EXIT_RETRY_KEY) or not _on_windows() or not shutil.which("docker")
            or svc.get("framework") != "rust" or svc.get("working_dir") not in (".", "", None)
            or not rust_local_exit_signature(lines)):
        return None
    info = analyze_polyglot(repo_dir, int(svc.get("port") or 0), [], [], force_container=True)
    if info is None or not info.services or not str(info.framework).endswith("_docker") or not info.run_command:
        return None
    run[RUST_LOCAL_EXIT_RETRY_KEY] = info.framework
    return {**svc, **info.services[0], "working_dir": "."}


# Fix #287: the app reads config from <config dir>/<APP_ENV>/ and died with "config file not found" because the env
# name was never set; the repo ships exactly one local/dev env directory -> ONE retry with that APP_ENV.
GO_APP_ENV_RETRY_KEY = "go_app_env_retry"
_CONFIG_NOT_FOUND = re.compile(r"config(?:uration)? file[^\n]*not found|failed to (?:load|read) config", re.IGNORECASE)
_LOCAL_ENV_DIRS = ("local", "dev", "development")
_CONFIG_EXTS = (".yaml", ".yml", ".toml", ".json", ".ini")
_APP_ENV_LITERAL = re.compile(r'"APP_ENV"')


def _has_config_files(d: Path) -> bool:
    try:
        return d.is_dir() and any(f.is_file() and f.suffix.lower() in _CONFIG_EXTS for f in d.iterdir())
    except OSError:
        return False


def go_app_env_name(repo_dir: Path) -> Optional[str]:
    """The single local-style env dir under config/ (config/<env>/*.yaml) when config/ itself holds no config file and
    the Go sources read the APP_ENV variable; None when absent, ambiguous or not wired to APP_ENV."""
    cfg = repo_dir / "config"
    if not cfg.is_dir() or cfg.is_symlink() or _has_config_files(cfg):
        return None
    envs = [n for n in _LOCAL_ENV_DIRS if _has_config_files(cfg / n)]
    if len(envs) != 1:
        return None
    for f in list(repo_dir.glob("**/*.go"))[:400]:
        if "vendor" in f.parts or f.name.endswith("_test.go"):
            continue
        try:
            if _APP_ENV_LITERAL.search(f.read_text(encoding="utf-8", errors="ignore")[:200_000]):
                return envs[0]
        except OSError:
            continue
    return None


def plan_go_app_env_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[tuple[dict, str]]:
    """Fix #287: container died with 'config file not found' -> ONE retry with `-e APP_ENV=<local env dir>`.
    Returns (new service, env name) and sets `run[GO_APP_ENV_RETRY_KEY]`; otherwise None and nothing changes."""
    cmd = svc.get("run_command") or ""
    if run.get(GO_APP_ENV_RETRY_KEY) or "docker run " not in cmd or "APP_ENV" in cmd:
        return None
    if not any(_CONFIG_NOT_FOUND.search(str(line)) for line in lines or ()):
        return None
    env = go_app_env_name(repo_dir)
    if not env:
        return None
    run[GO_APP_ENV_RETRY_KEY] = env
    return {**svc, "run_command": cmd.replace("docker run ", f"docker run -e APP_ENV={env} ", 1)}, env


def _go_target_listen_port(repo_dir: Path, target: str) -> Optional[int]:
    """`go run <target>` paketindeki tek sabit dinleme portu (yoksa ya da birden cok farkliysa None)."""
    pkg_dir = (repo_dir / target).resolve()
    try:
        pkg_dir.relative_to(repo_dir.resolve())
    except ValueError:
        return None
    if not pkg_dir.is_dir():
        return None
    ports: set[int] = set()
    for f in sorted(pkg_dir.glob("*.go"))[:60]:
        if f.name.endswith("_test.go"):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:200_000]
        except OSError:
            continue
        for m in _GO_LISTEN_LITERAL.finditer(text):
            n = int(next(g for g in m.groups() if g))
            if 1024 <= n <= 65535:
                ports.add(n)
    return next(iter(ports)) if len(ports) == 1 else None


def _go_main_target_legacy(repo_dir: Path) -> str:
    if (repo_dir / "main.go").exists():
        return "."
    mod_path = _go_module_path(repo_dir)
    mod_name = _go_module_short_name(repo_dir)
    for pattern in ("cmd/*/main.go", "cmd/main.go", "*/main.go"):
        hits = sorted(repo_dir.glob(pattern))
        if hits:
            if len(hits) > 1:
                def _key(h: Path) -> tuple[int, int, str]:
                    low = h.parent.name.lower()
                    mod_tie = 0 if (mod_name and low == mod_name and not _is_go_non_server(low)) else 1
                    return (-_go_pkg_score(h.parent, mod_path), mod_tie, h.parent.name)

                hits = sorted(hits, key=_key)
            return "./" + hits[0].parent.relative_to(repo_dir).as_posix()
    return "."


_GO_SERVER_CODE = re.compile(
    r"net/http|ListenAndServe|http\.Handle|http\.Serve|net\.Listen\b|gin-gonic|labstack/echo|gofiber|go-chi|gorilla/|grpc\.NewServer|\.Serve\(")
_GO_CLI_DEPS = re.compile(r"github\.com/(?:spf13/cobra|urfave/cli|alecthomas/kong)\b")
_GO_MOD_SERVER_DEPS = re.compile(
    r"gin-gonic/gin|labstack/echo|gofiber/fiber|go-chi/chi|gorilla/mux|google\.golang\.org/grpc")
_GO_NAME_SERVER = re.compile(r"^(server|api|web|serve)$|d$")
_GO_NON_SERVER = ("ctl", "cli", "client", "tool", "gen", "migrat", "bench", "example")


def _go_dockerfile_exposes(repo_dir: Path) -> bool:
    df = repo_dir / "Dockerfile"
    if not df.is_file():
        return False
    try:
        df_text = df.read_text(encoding="utf-8", errors="ignore")[:50_000]
    except OSError:
        return False
    return bool(re.search(r"^\s*EXPOSE\b", df_text, re.M | re.I))


def _go_cli_reason(repo_dir: Path) -> Optional[str]:
    """Go CLI karari. Once Fix #59 (go.mod CLI catisi + hicbir sunucu sinyali yok); olmazsa Fix #155 (secilen main
    paketi ve yerel paketleri uzerinden dinleme cagrisi yok)."""
    gomod = repo_dir / "go.mod"
    if not gomod.is_file():
        return None
    try:
        mod_text = gomod.read_text(encoding="utf-8", errors="ignore")[:100_000]
    except OSError:
        return None
    return (_go_cli_reason_gomod(repo_dir, mod_text) or _go_cli_reason_main(repo_dir)
            or _go_cli_reason_product_binary(repo_dir))


def _go_cli_reason_gomod(repo_dir: Path, mod_text: str) -> Optional[str]:
    """Fix #59: go.mod bilinen bir Go CLI catisi iceriyor ve ne kodda ne Dockerfile'da sunucu sinyali yoksa gerekce dondurur."""
    cli_match = _GO_CLI_DEPS.search(mod_text)
    if not cli_match:
        return None
    if _GO_MOD_SERVER_DEPS.search(mod_text):
        return None
    if _go_dockerfile_exposes(repo_dir):
        return None

    scanned = 0
    for f in iter_repo_files(repo_dir, (".go",), skip_dirs=SKIP_DIRS):
        if scanned >= 40:
            break
        if f.name.endswith("_test.go"):
            continue
        scanned += 1
        try:
            with f.open("r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read(100_000)
        except OSError:
            continue
        if _GO_SERVER_CODE.search(text):
            return None

    return f"Go CLI aracı ({cli_match.group(0)}); HTTP/gRPC sunucu sinyali yok"


# --- Fix #155: karar yalniz secilen main paketi ve onun yerel (ayni modul) paketleri uzerinden verilir ------------
_GO_TOKENS = re.compile(
    r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|`[^`]*`|'(?:\\.|[^'\\\n])+'", re.S)
_GO_LISTEN_CALL = re.compile(
    r"\bListen\w*\s*\(|\.Serve(?:TLS|Conn|Unix|Listener)?\s*\(|\bhttp\.Serve(?:TLS)?\s*\(|\bgrpc\w*\.NewServer\s*\(")
_GO_FRAMEWORK_CALL = re.compile(
    r"\.(?:Run|RunTLS|RunUnix|RunFd|Start|StartTLS|StartAutoTLS|StartServer|Spin|Serve\w*|Listen\w*)\s*\(")
_GO_WEB_FRAMEWORKS = re.compile(
    r"gin-gonic/gin|labstack/echo|gofiber/fiber|cloudwego/hertz|kataras/iris|beego/|gobuffalo/buffalo|go-martini|"
    r"valyala/fasthttp|emicklei/go-restful|revel/revel|zeromicro/go-zero|gogf/gf|goravel/|urfave/negroni|"
    r"go\.uber\.org/fx|caddyserver/|gofr\.dev|go-chi/chi|gorilla/mux|julienschmidt/httprouter|labstack/")
_GO_CLI_IMPORT = re.compile(
    r"^(?:flag|github\.com/(?:spf13/(?:cobra|pflag)|urfave/cli(?:/v\d+)?|alecthomas/(?:kong|kingpin)(?:/v\d+)?|"
    r"jessevdk/go-flags|peterbourgon/ff(?:/v\d+)?|mitchellh/cli|docopt/docopt-go|integrii/flaggy))$")
_GO_EXTERNAL_SERVER_HINT = re.compile(r"(?:^|/)(?:server|servers|serve|httpserver|webserver|endless|graceful|autotls|ngrok)(?:/|$)")
_GO_SERVE_SUBCOMMAND = re.compile(
    r"""(?:\bUse\s*:\s*|\bcase\s+|\.Command\(\s*|NewFlagSet\(\s*|==\s*|\bcmd:\s*)"""
    r"""["`](?:serve|server|runserver|listen|daemon|dashboard)\b[^"`]*["`]""", re.I)
_GO_SERVE_NAME = re.compile(r"""\bName\s*:\s*["`](?:serve|server|runserver|listen|daemon|dashboard)\b[^"`]*["`]""", re.I)
_GO_NAMED_CMD_LIBS = re.compile(r"urfave/cli|mitchellh/cli|peterbourgon/ff|google/subcommands|integrii/flaggy")  # `Name:` komut adi
_GO_SERVE_FIELD = re.compile(r"^\s*Serve\w*\s+\*?\w*(?:Cmd|Command)\b", re.M)  # kong: `Serve ServeCmd`
_GO_CLOSURE_MAX_PKGS = 150
_GO_CLOSURE_MAX_FILES = 600
# Fix #348: tek buyuk kaynak dosya (335 KB'lik ayiklayici) kapsama analizini sessizce iptal edip Fix #155/#319'u
# devre disi birakiyordu; sinir artik yalniz uretilmis veri dosyalarini (~MB) disarida birakir. Dosya sayisi ayni.
_GO_CLOSURE_MAX_BYTES = 1_000_000


def _go_split_source(text: str) -> tuple[str, str]:
    """(yorumsuz metin: ham dizge icerikleri bos, "..." dizgeleri duruyor; yorumsuz + tum dizgeleri bosaltilmis kod).
    Dizge/kod sablonlari ve yorumlar dinleme sinyali sayilmaz."""
    def _nocomment(m: re.Match) -> str:
        t = m.group(0)
        if t.startswith("/"):
            return "\n" * t.count("\n") + " "
        # ham (`...`) dizgeler kod sablonudur: icindeki `import "..."` satirlari gercek import degildir
        return "\n" * t.count("\n") + "``" if t[0] == "`" else t

    def _code(m: re.Match) -> str:
        t = m.group(0)
        if t.startswith("/"):
            return "\n" * t.count("\n") + " "
        return "\n" * t.count("\n") + ('""' if t[0] in "\"`" else "''")

    return _GO_TOKENS.sub(_nocomment, text), _GO_TOKENS.sub(_code, text)


def _go_imports(nocomment: str) -> list[str]:
    imports = [m.group(1) for m in re.finditer(r'^\s*import\s+(?:[.\w]+\s+)?"([^"]+)"', nocomment, re.M)]
    for m in re.finditer(r"^\s*import\s*\((.*?)\)", nocomment, re.M | re.S):
        imports.extend(re.findall(r'"([^"]+)"', m.group(1)))
    return imports


def _go_pkg_files(pkg_dir: Path) -> Optional[list[Path]]:
    """Klasorun _test olmayan, ignore etiketsiz .go dosyalari; okunamazsa None."""
    try:
        names = sorted(n for n in os.listdir(pkg_dir) if n.endswith(".go") and not n.endswith("_test.go"))
    except OSError:
        return None
    out = []
    for n in names:
        try:
            with (pkg_dir / n).open("r", encoding="utf-8", errors="ignore") as fh:
                head = fh.read(4000)
        except OSError:
            return None
        m = re.search(r"^package\s+\w+", head, re.M)
        if not (m and _GO_BUILD_IGNORE.search(head[:m.start()])):
            out.append(pkg_dir / n)
    return out


def _go_dockerfile_serves(repo_dir: Path) -> bool:
    """Dockerfile CMD/ENTRYPOINT'i `serve`/`server` alt komutu calistiriyor mu (Fix #155: sunucu kalir)."""
    df = repo_dir / "Dockerfile"
    try:
        text = df.read_text(encoding="utf-8", errors="ignore")[:50_000] if df.is_file() else ""
    except OSError:
        return False
    return bool(re.search(r"^\s*(?:CMD|ENTRYPOINT)\b[^\n]*\b(?:serve|server|runserver)\b", text, re.M | re.I))


def _go_cli_reason_main(repo_dir: Path, target: Optional[str] = None) -> Optional[str]:
    """Fix #155: secilen main paketi ve onun yerel paketleri (gecisli, ayni modul) dinleme cagrisi icermiyor ve CLI
    kanitina (CLI catisi, `flag`, os.Args) sahipse Go CLI/kod uretici aracidir. Kuskuda None (bugunku sonuc)."""
    if _go_dockerfile_exposes(repo_dir) or _go_dockerfile_serves(repo_dir):
        return None
    mod = _go_module_path(repo_dir)
    if not mod:
        return None
    scan = _go_scan_packages(repo_dir)
    if scan.truncated:
        return None
    target = target or _go_main_target(repo_dir)
    key = "." if target == "." else target[2:]
    if key not in scan.pkgs or not scan.pkgs[key][1]:
        return None
    mod_prefix = mod + "/"
    queue = [key]
    seen = {key}
    files_read = 0
    cli_evidence = False
    fw_imported = False
    framework_calls = False
    while queue:
        rel = queue.pop()
        pkg_dir = repo_dir if rel == "." else repo_dir / rel
        files = _go_pkg_files(pkg_dir)
        if not files:
            return None  # yerel paket okunamiyor/cozulemiyor
        for f in files:
            files_read += 1
            if files_read > _GO_CLOSURE_MAX_FILES:
                return None
            try:
                if f.stat().st_size > _GO_CLOSURE_MAX_BYTES:
                    return None
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return None
            nocomment, code = _go_split_source(text)
            imports = _go_imports(nocomment)
            if _GO_LISTEN_CALL.search(code) or _GO_SERVE_SUBCOMMAND.search(nocomment) or _GO_SERVE_FIELD.search(code):
                return None
            if _GO_SERVE_NAME.search(nocomment) and any(_GO_NAMED_CMD_LIBS.search(i) for i in imports):
                return None  # urfave/cli: `Name: "serve"` alt komutu (Name baska yerlerde sablon ayari olabilir)
            if _GO_FRAMEWORK_CALL.search(code):
                framework_calls = True
            if re.search(r"\bos\.Args\b", code):
                cli_evidence = True
            for imp in imports:
                if imp == mod or imp.startswith(mod_prefix):
                    sub = "." if imp == mod else imp[len(mod_prefix):].strip("/")
                    if sub in seen:
                        continue
                    # alt modul (kendi go.mod'u olan klasor) ya da olmayan klasor: cozulemedi
                    parts = [] if sub == "." else sub.split("/")
                    if any((repo_dir.joinpath(*parts[:i]) / "go.mod").is_file() for i in range(1, len(parts) + 1)):
                        return None
                    seen.add(sub)
                    if len(seen) > _GO_CLOSURE_MAX_PKGS:
                        return None
                    queue.append(sub)
                    continue
                if _GO_CLI_IMPORT.match(imp):
                    cli_evidence = True
                if _GO_WEB_FRAMEWORKS.search(imp):
                    fw_imported = True
                if "." in imp.split("/")[0] and _GO_EXTERNAL_SERVER_HINT.search(imp):
                    return None  # dinlemeyi dis bir kitaplik ustleniyor olabilir
    if fw_imported and framework_calls:
        return None
    if not cli_evidence:
        return None
    return (f"Fix #155: Go CLI aracı; seçilen main paketi ({target}) ve yerel paketleri ({len(seen)}) "
            "dinleme çağrısı içermiyor")


def _go_cli_reason_product_binary(repo_dir: Path) -> Optional[str]:
    """Fix #319: secilen main paketi sunucu yardimcisi (orn. cmd/apidiag) ama README'nin belgeledigi urun binary'si
    (modul adiyla ayni cmd/<ad>) dinleme cagrisi icermeyen bir CLI ise proje CLI aracidir; yardimci sunucuya
    README'nin CLI argumanlari verilip kosturulmaz. README'de o binary'nin cagrisi yoksa ya da cmd/<ad> sunucuysa None."""
    name = _go_module_short_name(repo_dir)
    target = _go_main_target(repo_dir)
    product = f"./cmd/{name}"
    if target == product or not (repo_dir / "cmd" / name).is_dir():
        return None
    from backend.services.readme_args import _readme_invocations
    if next(iter(_readme_invocations(repo_dir, [name])), None) is None:
        return None
    reason = _go_cli_reason_main(repo_dir, product)
    if not reason:
        return None
    return f"Fix #319: Go CLI ürünü {product} (README'de belgeli); seçilen {target} yardımcı sunucu. " + reason


_GO_LOCAL_SERVER_SEGMENTS = frozenset({
    "server",
    "servers",
    "webhook",
    "webhooks",
    "httpserver",
    "apiserver",
    "grpcserver",
})


def _has_local_server_import(text: str, module_path: str) -> bool:
    """Fix #73: Yorumlar haric import bloklarinda ayni modul altinda sunucu/webhook paketi var mi."""
    cleaned = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    cleaned = re.sub(r"//[^\n]*", "", cleaned)
    imports: list[str] = []
    for m in re.finditer(r'^\s*import\s+(?:[.\w]+\s+)?"([^"]+)"', cleaned, re.M):
        imports.append(m.group(1))
    for m in re.finditer(r"^\s*import\s*\((.*?)\)", cleaned, re.M | re.S):
        imports.extend(re.findall(r'"([^"]+)"', m.group(1)))
    mod_prefix = f"{module_path}/" if module_path else ""
    for imp in imports:
        if mod_prefix and imp.startswith(mod_prefix):
            rel = imp[len(mod_prefix):]
        elif not mod_prefix and imp.startswith(("pkg/", "internal/", "cmd/internal/", "./", "../")):
            rel = imp
        else:
            continue
        if any(seg.lower() in _GO_LOCAL_SERVER_SEGMENTS for seg in rel.split("/") if seg):
            return True
    return False


def _go_pkg_score(pkg_dir: Path, module_path: str = "") -> int:
    """Go main paketinin sunucu olasiligi: kod/yerel import isaretleri (+4, tek kez; yalniz HTTP istemcisi +1,
    Fix #695), sunucu adi (+2), CLI/arac adi (-3)."""
    from backend.services import go_server_signal
    score = 0
    has_server_signal = has_client = False
    read = 0
    for f in sorted(pkg_dir.glob("*.go")):
        if f.name.endswith("_test.go") or read >= 20:
            continue
        read += 1
        try:
            with f.open("r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read(100_000)
        except OSError:
            continue
        code = bool(_GO_SERVER_CODE.search(text))
        client = code and go_server_signal.client_only(text) and not _GO_SERVER_CODE.search(text.replace("net/http", ""))
        has_client = has_client or client
        if (code and not client) or _has_local_server_import(text, module_path) \
                or go_server_signal.delegates_to_listener(text, module_path, pkg_dir):
            has_server_signal = True
            break
    if has_server_signal:
        score += 4
    elif has_client:
        score += 1
    low = pkg_dir.name.lower()
    if _GO_NAME_SERVER.search(low):
        score += 2
    if _is_go_non_server(low):
        score -= 3
    return score


PRE_MODULE_GO_MARKERS = ("Gopkg.toml", "Gopkg.lock", "glide.yaml", "Godeps/Godeps.json")
_IMPORT_COMMENT = re.compile(r'^package\s+\w+\s*//\s*import\s+"([^"]+)"', re.M)


def infer_go_module_path(repo_dir: Path) -> str:
    """go.mod'suz (dep/glide donemi) repo icin modul yolu: import yorumu > Gopkg/glide adi > git origin > klasor adi."""
    for f in iter_repo_files(repo_dir, (".go",), max_files=100, skip_dirs=SKIP_DIRS):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:5000]
        except OSError:
            continue
        m = _IMPORT_COMMENT.search(text)
        if m:
            return m.group(1)
    for name, pattern in (("Gopkg.toml", r'^\s*name\s*=\s*"([^"]+)"'), ("glide.yaml", r"^package:\s*(\S+)")):
        f = repo_dir / name
        if f.exists():
            text = f.read_text(encoding="utf-8", errors="ignore")
            if name == "Gopkg.toml":
                # [[constraint]] adlari bagimlilik; yalniz [prune]/proje ust duzeyi degil -> ust duzey name yok sayilir
                text = re.split(r"^\s*\[", text, maxsplit=1, flags=re.M)[0]
            m = re.search(pattern, text, re.M)
            if m:
                return m.group(1)
    cfg = repo_dir / ".git" / "config"
    if cfg.exists():
        m = re.search(r"\[remote \"origin\"\][^\[]*?url\s*=\s*(\S+)", cfg.read_text(encoding="utf-8", errors="ignore"), re.S)
        if m:
            u = re.sub(r"\.git$", "", m.group(1).strip())
            g = re.match(r"(?:https?://(?:[^@/]+@)?|ssh://git@|git@)github\.com[:/]([^/]+)/([^/]+)$", u)
            if g:
                return f"github.com/{g.group(1)}/{g.group(2)}"
    return repo_dir.name


_BUILD_RUN = re.compile(
    r"^\s*RUN\b.*\b(go\s+(build|install)|cargo\s+build|(npm|yarn|pnpm)\s+(run\s+)?build|mvn|mvnw|gradle|gradlew|make|msbuild|dotnet\s+(build|publish))\b",
    re.I | re.M)
_PREBUILT_DIRS = ("bin", "dist", "build", "target")


def dockerfile_needs_prebuilt(repo_dir: Path) -> bool:
    """Dockerfile derlenmis ciktiyi (bin/, dist/ ...) COPY'liyor ama kendisi derlemiyor: tek basina insa edilemez."""
    df = repo_dir / "Dockerfile"
    if not df.exists():
        return False
    text = df.read_text(encoding="utf-8", errors="ignore").replace("\\\n", " ")
    if re.search(r"^\s*FROM\b.*\bAS\b", text, re.M | re.I) or _BUILD_RUN.search(text):
        return False
    ignored = set()
    gi = repo_dir / ".gitignore"
    if gi.exists():
        for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip().strip("/")
            if line and not line.startswith(("#", "!")) and not any(c in line for c in "*?["):
                ignored.add(line.rstrip("/"))
    for m in re.finditer(r"^\s*(?:COPY|ADD)\s+(.+)$", text, re.M | re.I):
        args = [a for a in m.group(1).split() if not a.startswith("--")]
        for src in args[:-1]:
            src = src.lstrip("./").rstrip("/")
            if src.startswith("[") or not src:
                continue
            first = src.split("/")[0]
            if first in _PREBUILT_DIRS or src in ignored or first in ignored:
                return True
    return False


RUST_WEB_DEPS = ("axum", "actix-web", "rocket", "warp", "hyper", "tide", "poem", "salvo", "tower-http")
_RUST_CLI_CRATES = {"clap", "structopt", "argh", "bpaf", "pico-args", "lexopt"}
_RUST_SERVER_CRATES = {
    "axum", "actix-web", "rocket", "warp", "tide", "hyper", "tonic", "poem", "salvo",
    "rouille", "tiny-http", "trillium", "ntex", "gotham", "tower-http", "fibers-http-server",
    "nickel", "iron",
}
_RUST_SERVER_CODE = re.compile(
    r"TcpListener::bind|HttpServer::new|Server::bind|axum::serve|warp::serve|rocket::build"
)
# Fix #70: rustc_driver kullanan derleyici suruculeri (orn. clippy-driver) CLI sayilir
_RUST_DRIVER_CODE = re.compile(
    r"(?:\bextern\s+crate\s+rustc_driver\b|\buse\s+rustc_driver\b|\brustc_driver::)"
)
# Fix #71: dinleyen sunucu dongusu / servis cagrisi; varsa port yoklamasi istisnasi uygulanmaz
_RUST_LISTEN_LOOP = re.compile(r"\baccept\s*\(|\bincoming\s*\(|\bserve\s*\(|HttpServer|hyper::Server")


def _rust_bind_call_end(text: str, start: int) -> Optional[int]:
    """`TcpListener::bind(` cagrisinin kapanan parantezinden sonraki indeks; dengesizse None."""
    i = text.find("(", start)
    if i < 0 or text[start:i].strip() != "TcpListener::bind":
        return None
    depth, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _rust_bind_is_probe(text: str, m: "re.Match[str]") -> bool:
    """Fix #71: bind sonucu yalniz `.is_err()`/`.is_ok()`, `if let Err(..) =` ya da `match .. Err` ile
    denetleniyorsa (port musaitlik yoklamasi) True. Emin olunamayan her bicim False (sunucu sayilir)."""
    end = _rust_bind_call_end(text, m.start())
    if end is None:
        return False
    rest = text[end:]
    if re.match(r"\s*(?:\.await\s*)?\.is_(?:err|ok)\s*\(\s*\)", rest):
        return True
    pre = re.sub(r"(?:\w+::)*$", "", text[:m.start()])
    if re.search(r"\bif\s+let\s+Err\s*\([^()]*\)\s*=\s*$", pre):
        return True
    if re.search(r"\bmatch\s+$", pre):
        return bool(re.match(r"\s*(?:\.await\s*)?\{", rest)) and "Err" in rest[:2000]
    let = re.search(r"\blet\s+(?:mut\s+)?([A-Za-z_]\w*)\s*(?::[^=;]*)?=\s*$", pre)
    semi = re.match(r"\s*(?:\.await\s*)?;", rest)
    if not let or not semi or let.group(1) == "_" or let.group(1).startswith("_"):
        return False
    name = let.group(1)
    after = end + semi.end()
    uses = list(re.finditer(rf"\b{re.escape(name)}\b", text[after:]))
    if not uses:
        return False
    for u in uses:
        p = after + u.start()
        if re.match(rf"{re.escape(name)}\s*\.\s*is_(?:err|ok)\s*\(\s*\)", text[p:]):
            continue
        if re.search(r"(?:\bif\s+let\s+Err\s*\([^()]*\)\s*=\s*|\bmatch\s+)$", text[:p]):
            continue
        return False
    return True


def _rust_file_is_port_probe(text: str) -> bool:
    """Fix #71: dosyadaki tum sunucu kalibi eslesmeleri port yoklamasi bicimindeki TcpListener::bind ise True."""
    if _RUST_LISTEN_LOOP.search(text):
        return False
    matches = list(_RUST_SERVER_CODE.finditer(text))
    return bool(matches) and all(
        mm.group(0) == "TcpListener::bind" and _rust_bind_is_probe(text, mm) for mm in matches)


SERVER_HINTS = ("server", "api", "gateway", "web", "daemon", "service", "backend", "proxy", "app")
NON_SERVER_HINTS = ("client", "cli", "tool", "bench", "example", "test", "migrat", "gen", "admin")


def _rust_cli_reason(repo_dir: Path) -> Optional[str]:
    """Fix #60: Cargo.toml bilinen bir Rust CLI crate'i iceriyor ve sunucu sinyali yoksa gerekce dondurur."""
    cargo_toml = repo_dir / "Cargo.toml"
    if not cargo_toml.is_file():
        return None
    root = _toml(cargo_toml)
    if not root:
        return None

    # Fix #67: manifest dizini ile birlikte tutulur; sunucu crate'i yalniz binary ureten uyede (src/main.rs,
    # src/bin/*, [[bin]]) ya da kok pakette karar verir. Yalniz kutuphane uyesinin ve kok
    # [workspace.dependencies] bildiriminin (kullanim degil) sunucu bagimliligi CLI kararini ezmez.
    manifests: list[tuple[Path, dict]] = [(repo_dir, root)]
    for pattern in (root.get("workspace") or {}).get("members") or []:
        if not isinstance(pattern, str) or not pattern.strip():
            continue
        try:
            member_dirs = sorted(repo_dir.glob(pattern))
        except (ValueError, NotImplementedError):
            continue
        for d in member_dirs:
            if (d / "Cargo.toml").is_file() and d.resolve() != repo_dir.resolve():
                m = _toml(d / "Cargo.toml")
                if m:
                    manifests.append((d, m))

    cli_crate: Optional[str] = None
    has_rustc_driver = False
    bins: list[str] = []
    skipped: list[str] = []
    lib_only_dirs: list[Path] = []  # Fix #71: .rs taramasinda uye siniri
    for d, m in manifests:
        is_root = d is repo_dir
        try:
            crate_bins = _crate_bins(d, m)  # Fix #69: tek yardimci ([[bin]], src/bin/<ad>/main.rs)
            bins.extend(crate_bins)
            lib_only = not is_root and not crate_bins
        except (OSError, TypeError, AttributeError):
            lib_only = False
        if lib_only:
            lib_only_dirs.append(d)
        ws_deps = list(((m.get("workspace") or {}).get("dependencies") or {}).keys())
        for dep in list((m.get("dependencies") or {}).keys()) + ws_deps:
            norm = dep.lower().replace("_", "-")
            if norm in _RUST_SERVER_CRATES:
                if lib_only or (is_root and dep in ws_deps and dep not in (m.get("dependencies") or {})):
                    where = d.relative_to(repo_dir).as_posix() if not is_root else "Cargo.toml [workspace.dependencies]"
                    if where not in skipped:
                        skipped.append(where)
                    continue
                return None
            if norm == "rustc-driver":
                has_rustc_driver = True
            if cli_crate is None and norm in _RUST_CLI_CRATES:
                cli_crate = dep

    all_cargo_bins = bool(bins) and all(b.startswith("cargo-") for b in bins)

    df = repo_dir / "Dockerfile"
    if df.is_file():
        try:
            df_text = df.read_text(encoding="utf-8", errors="ignore")[:50_000]
        except OSError:
            df_text = ""
        if re.search(r"^\s*EXPOSE\b", df_text, re.M | re.I):
            return None

    member_dirs_all = [d for d, _ in manifests if d is not repo_dir]
    fix71: list[str] = []
    for f in iter_repo_files(repo_dir, (".rs",), max_files=40, skip_dirs=SKIP_DIRS):
        try:
            with f.open("r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read(100_000)
        except OSError:
            continue
        hit = _RUST_SERVER_CODE.search(text)
        if hit:
            # Fix #71: dosya en derin uyeye eslenir; binary uretmeyen workspace uyesinin dinleme kodu ve
            # yalniz port musaitlik yoklamasi olan TcpListener::bind sunucu sinyali sayilmaz.
            owners = [d for d in member_dirs_all if f.is_relative_to(d)]
            owner = max(owners, key=lambda d: len(d.parts)) if owners else None
            rel = f.relative_to(repo_dir).as_posix()
            if owner is not None and owner in lib_only_dirs:
                fix71.append(f"Fix #71: {rel} içindeki {hit.group(0)} yalnız kütüphane üyesi kodu, "
                             f"sunucu sinyali sayılmadı")
            elif _rust_file_is_port_probe(text):
                fix71.append(f"Fix #71: {rel} içindeki TcpListener::bind yalnız port müsaitlik denetimi, "
                             f"sunucu sinyali sayılmadı")
            else:
                return None
        if _RUST_DRIVER_CODE.search(text):
            has_rustc_driver = True

    if cli_crate:
        reason = f"Rust CLI aracı ({cli_crate}); HTTP/RPC sunucu sinyali yok"
    elif all_cargo_bins or has_rustc_driver:
        ad = ", ".join(dict.fromkeys(bins)) if bins else "rustc_driver"
        reason = f"Fix #70: cargo alt komutu / rustc sürücüsü binary'si ({ad}) CLI sayıldı"
    else:
        return None
    if skipped:  # Fix #67: atlanan sunucu bagimliligi CLI gerekcesine not olarak eklenir (detected_files)
        reason += "; " + "; ".join(
            f"Fix #67: yalnız kütüphane üyesindeki sunucu bağımlılığı ({w}) CLI kararını ezmedi" for w in skipped)
    if fix71:  # Fix #71: en cok 5 not
        reason += "; " + "; ".join(fix71[:5]) + (f"; Fix #71: +{len(fix71) - 5} dosya daha" if len(fix71) > 5 else "")
    return reason


def _toml(path: Path) -> dict:
    import tomllib
    try:
        return tomllib.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _crate_bins(crate_dir: Path, manifest: dict) -> list[str]:
    """Crate'in binary adlari: [[bin]] name, src/main.rs (paket adi), src/bin/*.rs ve src/bin/<ad>/main.rs.

    Fix #69 (zebra): `zebrad` yalniz src/bin/zebrad/main.rs bicimindeydi, gorulmuyordu. Kirik [[bin]] atlanir.
    """
    pkg = manifest.get("package") or {}
    if not isinstance(pkg, dict):
        pkg = {}
    raw = manifest.get("bin")
    bins: list[str] = []
    claimed: set[str] = set()  # [[bin]] path'i: ayni dosyanin otomatik adi (clippy: cargo-clippy=src/main.rs) eklenmez
    for b in raw if isinstance(raw, list) else []:
        name = b.get("name") if isinstance(b, dict) else None
        if isinstance(name, str) and name.strip() and name not in bins:
            bins.append(name)
            path = b.get("path")
            if isinstance(path, str):
                claimed.add(path.replace("\\", "/").lstrip("./"))
    name = pkg.get("name")
    if ((crate_dir / "src" / "main.rs").exists() and "src/main.rs" not in claimed
            and isinstance(name, str) and name and name not in bins):
        bins.append(name)
    bin_dir = crate_dir / "src" / "bin"
    found = [(f.stem, f"src/bin/{f.name}") for f in bin_dir.glob("*.rs")]
    found += [(f.parent.name, f"src/bin/{f.parent.name}/main.rs") for f in bin_dir.glob("*/main.rs")]
    bins += sorted({b for b, p in found if p not in claimed and b not in bins})
    return bins


def _cargo_run(repo_dir: Path) -> str:
    """Workspace'te ya da birden cok binary'de `cargo run` belirsiz: sunucu olan binary'yi sec.

    olo-toolgate: `cargo run` istemci binary'sini secmisti. default-run varsa ona uyulur; yoksa web catisina
    bagimli ya da adi sunucu gibi olan binary one cikar, client/cli gibi adlar geri duser.
    """
    root = _toml(repo_dir / "Cargo.toml")
    pkg = root.get("package") or {}
    if pkg.get("default-run"):
        return "cargo run"
    crates = []
    if pkg:
        crates.append((repo_dir, root))
    for pattern in (root.get("workspace") or {}).get("members") or []:
        if not isinstance(pattern, str):
            continue
        try:
            member_dirs = sorted(repo_dir.glob(pattern))
        except (ValueError, NotImplementedError):  # Fix #169: "." gecerli uye (kok), pathlib deseni reddeder
            continue
        for d in member_dirs:
            if (d / "Cargo.toml").exists() and d.resolve() != repo_dir.resolve():
                crates.append((d, _toml(d / "Cargo.toml")))
    # Fix #69: kok [workspace] default-members (cargo'nun varsayilan uyeleri) secimde onceliklidir
    default_dirs: set[Path] = set()
    for pattern in (root.get("workspace") or {}).get("default-members") or []:
        if isinstance(pattern, str) and pattern.strip():
            try:
                default_dirs.update(d.resolve() for d in repo_dir.glob(pattern))
            except (ValueError, NotImplementedError, OSError):
                continue
    candidates = []
    for crate_dir, manifest in crates:
        mpkg = manifest.get("package") or {}
        name = mpkg.get("name")
        default_run = mpkg.get("default-run") if isinstance(mpkg.get("default-run"), str) else None
        is_default = crate_dir.resolve() in default_dirs
        deps = " ".join((manifest.get("dependencies") or {}).keys())
        web = any(re.search(rf"(^|\s){re.escape(w)}(\s|$)", deps) for w in RUST_WEB_DEPS)
        for b in _crate_bins(crate_dir, manifest):
            low = b.lower()
            score = 3 * web + sum(h in low for h in SERVER_HINTS) - 2 * sum(h in low for h in NON_SERVER_HINTS)
            # Fix #69 puan demeti: (kok default-members uyesi, sunucu puani, uyenin default-run binary'si,
            # paket adiyla ayni ad). Uye default-run'i yalniz kendi binary'leri arasinda secer; workspace'te
            # uyeyi one cikarmaz (olo-toolgate: istemci uyesinde default-run var, sunucu gateway kalmali, Fix #31).
            candidates.append(((is_default, score, default_run == b, b == name), name or "", b))
    root_has_bin = bool(pkg) and bool(_crate_bins(repo_dir, root))
    if len(candidates) <= 1 and pkg and root_has_bin:  # Fix #125: kok paket yalniz kutuphaneyse -p ile uye secilir
        return "cargo run"
    if not candidates:
        return "cargo run"
    # esitlikte alfabetik (uye, binary) sirasi: max() siralanmis listede ilk en buyugu dondurur
    key, crate, binary = max(sorted(candidates, key=lambda c: (c[1], c[2])), key=lambda c: c[0])
    return f"cargo run -p {crate} --bin {binary}" if crate else f"cargo run --bin {binary}"


_LOCK_RACK = re.compile(r"^    rack \((\d+)\.", re.MULTILINE)
_RACK_SERVERS = (
    ("puma", "bundle exec puma -b tcp://0.0.0.0:{port}"),
    ("thin", "bundle exec thin start -a 0.0.0.0 -p {port}"),
    ("unicorn", "bundle exec unicorn -o 0.0.0.0 -p {port}"),
)


def _rack_run(repo_dir: Path, gemfile: str, port: int) -> str:
    """Fix #142: Rack 3 'rackup'i ayri gem'e ayirdi; kilitsiz ya da rack>=3 kilitli projede 'bundle exec rackup'
    "bundler: command not found: rackup" verir (Gaeuly/shorty-api). Gemfile/kilitte sunucu varsa config.ru onunla
    calistirilir; rackup gem'i bildirilmisse ya da kilitte rack<3 ise rackup korunur.
    """
    rackup = f"bundle exec rackup -o 0.0.0.0 -p {port}"
    lock = read_text_any(repo_dir / "Gemfile.lock") if (repo_dir / "Gemfile.lock").is_file() else ""
    m = _LOCK_RACK.search(lock)
    if _has_gem(gemfile, "rackup") or re.search(r"^    rackup \(", lock, re.MULTILINE) or (m and int(m.group(1)) < 3):
        return rackup
    for gem, cmd in _RACK_SERVERS:
        if _has_gem(gemfile, gem) or re.search(rf"^    {gem} \(", lock, re.MULTILINE):
            return cmd.format(port=port)
    return rackup


def _ruby_gem_library_reason(repo_dir: Path) -> Optional[str]:
    """Fix #142: kokte *.gemspec + Gemfile'da 'gemspec' + kokte config.ru/Rails yok -> Ruby gem kutuphanesi
    (IzumiSy/sinatra-validation: ornek uygulama example/ altinda)."""
    gemfile = read_text_any(repo_dir / "Gemfile") if (repo_dir / "Gemfile").is_file() else ""
    if not any(repo_dir.glob("*.gemspec")) or not re.search(r"^\s*gemspec\b", gemfile, re.MULTILINE):
        return None
    # Fix #241: bin/rails tek basina Rails uygulamasi kaniti degildir (gem'lerde Bundler binstub'i); uygulama icin
    # config/application.rb de gerekir (Betterment/webvalve: gemspec + bin/rails, config/ yok).
    binstub = repo_dir / "bin" / "rails"
    rails_app = binstub.is_file() and ((repo_dir / "config" / "application.rb").exists()
                                       # motor: bin/rails APP_PATH/ENGINE_ROOT ile test/dummy uygulamasini calistirir
                                       # (seuros/action_mcp: onceki turda basarili)
                                       or re.search(r"\b(?:APP_PATH|ENGINE_ROOT)\b", read_text_any(binstub)) is not None)
    if (repo_dir / "config.ru").exists() or rails_app or _has_gem(gemfile, "rails"):
        return None
    return "library: Ruby gem (kökte .gemspec, Gemfile 'gemspec', kökte config.ru ve config/application.rb yok) — Fix #142/#241"


# Fix #146: composer:2 imaji intl/zip/gd/bcmath gibi eklentileri icermez; capell, RAWeb, serveroshq/panel ve
# project-real-estate 'requires ext-intl ...' ile dustu. Gerekenler resmi php:X-cli imajinda surumu sabitlenmis
# install-php-extensions betigiyle kurulur (yeniden uretilebilirlik icin 'latest' degil).
PHP_EXT_INSTALLER = ("https://github.com/mlocati/docker-php-extension-installer/releases/download/2.13.4/"
                     "install-php-extensions")
# Fix #210: resmi php:X-cli (Debian) imajinda git ve unzip yok; composer post-install betigi (`git config ...`,
# RAWeb: cikis 127) ve kaynaktan indirme (project-real-estate: "git was not found") dusuyor. Yalniz konteynerde,
# composer'dan once kurulur; apt hatasi uyari yazar, kuruluma devam edilir. Cift tirnak/dolar yok (sh -c "...").
PHP_GIT_PRELUDE = ("(apt-get update && apt-get install -y --no-install-recommends git unzip"
                   " || echo 'UYARI: git/unzip kurulamadi, kuruluma devam ediliyor')")
# php:8.x-cli imajinda derlenmis gelen eklentiler (php -m)
_PHP_BUILTIN_EXTS = frozenset({
    "core", "ctype", "curl", "date", "dom", "fileinfo", "filter", "hash", "iconv", "json", "libxml", "mbstring",
    "mysqlnd", "openssl", "pcre", "pdo", "pdo_sqlite", "phar", "posix", "random", "readline", "reflection",
    "session", "simplexml", "sodium", "spl", "sqlite3", "standard", "tokenizer", "xml", "xmlreader", "xmlwriter",
    "zlib",
})
_PHP_EXT_NAME = re.compile(r"^[a-z0-9_]+$")


def _php_required_exts(repo_dir: Path) -> set[str]:
    """composer.json require/require-dev ve composer.lock packages/packages-dev icindeki ext-* adlari."""
    out: set[str] = set()

    def take(req) -> None:
        if isinstance(req, dict):
            out.update(k[4:].lower() for k in req if isinstance(k, str) and k.lower().startswith("ext-"))

    try:
        cj = json.loads(read_text_any(repo_dir / "composer.json"))
    except (OSError, ValueError):
        cj = {}
    if isinstance(cj, dict):
        take(cj.get("require"))
        take(cj.get("require-dev"))
    lock = repo_dir / "composer.lock"
    if lock.is_file():
        try:
            data = json.loads(read_text_any(lock))
        except (OSError, ValueError):
            data = {}
        for key in ("packages", "packages-dev"):
            for pkg in (data.get(key) or []) if isinstance(data, dict) else []:
                if isinstance(pkg, dict):
                    take(pkg.get("require"))
    return {e for e in out if _PHP_EXT_NAME.match(e)}


# Fix #305: .env / .env.example `DB_CONNECTION` surucusu (mysql/mariadb/pgsql); resmi php imajinda pdo_mysql / pdo_pgsql yoktur
# (RAWeb: `could not find driver`). Yalniz eklenti kurulumu zaten yapilacaksa listeye eklenir; sqlite ek bir sey istemez.
_PHP_DB_DRIVER_EXT = {"mysql": "pdo_mysql", "mariadb": "pdo_mysql", "pgsql": "pdo_pgsql"}
_PHP_DB_CONNECTION = re.compile(r"^\s*DB_CONNECTION\s*=\s*['\"]?([A-Za-z]+)['\"]?\s*(?:#.*)?$", re.MULTILINE)


def _php_compose_driver_ext(repo_dir: Path) -> Optional[str]:
    """Fix #854 (capell-app/capell b3a5fce): surucu yalniz compose'un uygulama ortaminda (`DB_CONNECTION: ${DB_CONNECTION:-mysql}`).
    Ayni ortam kapsayiciya verildigi icin eklentisiz goc `could not find driver` ile duser."""
    from backend.services import sidecars
    value = sidecars.compose_app_env(repo_dir).get("DB_CONNECTION")
    resolved = sidecars.resolve_vars(value, sidecars.compose_variables(repo_dir)) if value else None
    return _PHP_DB_DRIVER_EXT.get(str(resolved or "").lower())


def _php_db_driver_ext(repo_dir: Path) -> Optional[str]:
    for name in (".env", ".env.example"):
        path = repo_dir / name
        if not path.is_file():
            continue
        m = _PHP_DB_CONNECTION.search(read_text_any(path))
        if m:
            return _PHP_DB_DRIVER_EXT.get(m.group(1).lower())
    if declared := _php_compose_driver_ext(repo_dir):
        return declared
    from backend.services import laravel_db_sidecar  # Fix #493: surucu yalniz config/database.php varsayilaninda
    return _PHP_DB_DRIVER_EXT.get(laravel_db_sidecar.implicit_driver(repo_dir) or "")


def _php_missing_exts(repo_dir: Path) -> list[str]:
    """Eksik eklentiler; kurulum yapilacaksa Composer'in arsiv acmasi icin zip de eklenir."""
    from backend.services import laravel_db_sidecar
    missing = _php_required_exts(repo_dir) - _PHP_BUILTIN_EXTS
    implicit = laravel_db_sidecar.implicit_driver(repo_dir)
    if implicit:  # Fix #493: composer:2 imajinda pdo_mysql/redis yok, `package:discover` "could not find driver" ile duser
        missing |= {_PHP_DB_DRIVER_EXT[implicit]}
    elif not any((repo_dir / n).is_file() for n in (".env", ".env.example")) and (declared := _php_compose_driver_ext(repo_dir)):
        missing |= {declared}  # Fix #854
    if laravel_db_sidecar.needs_phpredis(repo_dir):  # Fix #493, #616
        missing |= {"redis"}
    if not missing:
        return []
    driver = _php_db_driver_ext(repo_dir)  # Fix #305
    return sorted(missing | {"zip"} | ({driver} if driver else set()))


# Fix #207: izin listesindeki php imaj surumleri (kucukten buyuge). Listede olmayan surume asla gecilmez.
_PHP_IMAGE_MINORS = ((8, 4), (8, 5))
_PHP_TERM = re.compile(r"(\^|~|>=|<=|!=|==|>|<|=)?v?(\d+)(?:\.(\d+|\*|x))?(?:\.(\d+|\*|x))?(?:\.(?:\d+|\*|x))?")


def _php_term_ok(op: str, parts: tuple, ver: tuple) -> bool:
    """Tek Composer teriminin (ornegin ^8.5, >=8.5.1) ver=(major, minor, patch) icin gecerliligi."""
    nums = [int(x) for x in parts if x is not None and x not in ("*", "x")]
    wild = any(x in ("*", "x") for x in parts if x is not None)
    low = tuple(nums + [0] * (3 - len(nums)))
    n = len(nums)
    if wild or (op in ("", "=", "==") and n < 3):
        # 8.* / 8.5 / 8.5.* -> verilen onekle baslayan her surum
        return tuple(ver[:n]) == tuple(nums)
    if op in ("=", "=="):
        return ver == low
    if op == ">=":
        return ver >= low
    if op == ">":
        return ver >= tuple(nums[:n - 1] + [nums[-1] + 1]) + (0,) * (3 - n) if n < 3 else ver > low
    if op == "<=":
        return ver < tuple(nums[:n - 1] + [nums[-1] + 1]) + (0,) * (3 - n) if n < 3 else ver <= low
    if op == "<":
        return ver < low
    if op == "^":
        if nums[0] > 0:
            return low <= ver < (nums[0] + 1, 0, 0)
        return low <= ver < (0, (nums[1] if n > 1 else 0) + 1, 0)
    if op == "~":
        if n == 1:
            return low <= ver < (nums[0] + 1, 0, 0)
        if n == 2:
            return low <= ver < (nums[0] + 1, 0, 0)  # Composer: ~8.5 == >=8.5 <9.0
        return low <= ver < (nums[0], nums[1] + 1, 0)
    return False


def _php_constraint_allows(constraint: str, ver: tuple):
    """Composer 'php' kisitini ver icin degerlendirir. Ayristirilamazsa None (belirsiz)."""
    text = re.sub(r"@\w+|-dev\b", "", constraint.strip())
    text = re.sub(r"(\^|~|>=|<=|!=|==|>|<|=)\s+", r"\1", text)
    if not text or "!=" in text or " - " in text or "-" in text.replace("-dev", ""):
        return None
    for alt in re.split(r"\s*\|\|?\s*", text):
        terms = [t for t in re.split(r"[\s,]+", alt) if t]
        if not terms:
            return None
        ok = True
        for t in terms:
            m = _PHP_TERM.fullmatch(t)
            if not m:
                return None
            if not _php_term_ok(m.group(1) or "", (m.group(2), m.group(3), m.group(4)), ver):
                ok = False
        if ok:
            return True
    return False


def _php_minor_ok(constraint: str, minor: tuple, strict: bool):
    """8.<minor> hatti kisiti karsiliyor mu (strict: patch 99; degilse patch 0 ya da 99)."""
    res = [_php_constraint_allows(constraint, minor + (p,)) for p in (0, 99)]
    if None in res:
        return None
    # strict (hedef imaj): son yama surumu (etiket en yeni yamayi tasir) karsilamali; degilse 8.4 icin biri yeterli
    return res[1] if strict else any(res)


def _php_image(repo_dir: Path) -> str:
    """composer.json 'php' kisiti PHP 7'yi isaret ediyorsa 7.4; yalniz 8.4'un karsilayamadigi, izin listesindeki
    bir alt sinir (ornegin ^8.5) varsa o imaj; aksi halde 8.4 (Fix #207: belirsizlikte cikti degismez)."""
    try:
        php = str((json.loads(read_text_any(repo_dir / "composer.json")).get("require") or {}).get("php") or "")
    except (OSError, ValueError, AttributeError):
        php = ""
    if re.match(r"^\s*[\^~>=]*\s*7\.", php) and "8" not in php:
        return "php:7.4-cli"
    if php.strip():
        try:
            if _php_minor_ok(php, _PHP_IMAGE_MINORS[0], strict=False) is False:  # 8.4 kesin karsilamiyor
                for minor in _PHP_IMAGE_MINORS[1:]:
                    if _php_minor_ok(php, minor, strict=True):
                        return f"php:{minor[0]}.{minor[1]}-cli"
        except (ValueError, IndexError, TypeError):
            pass
    return "php:8.4-cli"


_PHP_VENDOR_DIR_OK = re.compile(r"[A-Za-z0-9_./-]+")


def _php_vendor_volumes(repo_dir: Path) -> tuple:
    """Fix #150: Composer'in vendor klasorunu anonim Docker birimine tasir (konteyner yolu, /app altinda).

    Binlerce kucuk vendor dosyasini yavas Windows baglama noktasina yazmak `composer install`'i 720 sn'yi asirtiyor
    (HIPOTEZ, olculmedi). Guvenli degilse ya da hedef klasorde dosya varsa birim eklenmez: dolu bir vendor
    birimin altinda gizlenir. Hicbir hata istisna firlatmaz; kuskuda () doner.
    """
    try:
        cj_path = repo_dir / "composer.json"
        if not cj_path.is_file():
            return ()
        data = json.loads(read_text_any(cj_path))
        if not isinstance(data, dict):
            return ()
        rel = "vendor"
        config = data.get("config")
        if isinstance(config, dict) and "vendor-dir" in config:
            raw = config["vendor-dir"]
            if not isinstance(raw, str) or not raw or not _PHP_VENDOR_DIR_OK.fullmatch(raw) or ".." in raw:
                return ()  # guvensiz deger: varsayilan vendor'a da dusulmez
            if raw.startswith("/"):
                return ()
            rel = posixpath.normpath(raw)  # bastaki ./, sondaki /, cift egik cizgi
            if rel in ("", ".") or rel.startswith(("/", "..")):
                return ()  # /app'in kendisi: birim tum repoyu gizlerdi
        target = repo_dir / rel
        if target.exists():
            if not target.is_dir() or any(target.iterdir()):
                return ()
        return (f"/app/{rel}",)
    except Exception:  # bozuk JSON, okuma hatasi, izin hatasi: birimsiz devam
        return ()


def _has_gem(gemfile_text: str, *names: str) -> bool:
    """Gemfile satirlarinda `#` yorumunu soyarak tam gem bildirimini esler (kismi ad/yorum haric)."""
    if not gemfile_text or not names:
        return False
    targets = {n.lower() for n in names}
    for raw_line in gemfile_text.splitlines():
        code = raw_line.split("#", 1)[0]
        m = re.match(r"""^\s*gem(?:\s+|\s*\(\s*)(['"])([^'"]+)\1""", code, re.IGNORECASE)
        if m and m.group(2).lower() in targets:
            return True
    return False


# Fix #143/#167: bildirilen Hugo surumu imaj etiketini belirler. Oncelik: kokteki acik pin > config
# module.hugoVersion > tema min_version. Degerler once ham alinir, sonra _HUGO_VERSION_TEXT ile dogrulanir.
_HUGO_PIN = re.compile(r"""(?:HUGO_VERSION|hugo[-_]version)["']?[ \t]*[:=][ \t]*["']?([^"'\s,#}]+)""", re.IGNORECASE)
_HUGO_VERSION_TEXT = re.compile(r"v?(\d+\.\d+(?:\.\d+)?)")
HUGO_LATEST_TAG = (0, 154, 5)  # hugomods/hugo:exts = 0.154.5; 'exts-' etiketi bundan sonra yayimlanmiyor
# 2026-12-18 hugomods etiket listesi: minor -> en buyuk patch. 0.154.5'e kadar 'exts-X.Y.Z'; sonrasi duz
# 'X.Y.Z' (BUILD_TAGS=extended ile derlenmis). 0.111.0-2, 0.139.1 (exts) ve 0.166+ yok.
_HUGO_PATCHES = dict(zip(range(111, 166), (
    3, 7, 0, 1, 4, 1, 0, 2, 0, 4, 2, 0, 8, 1, 7, 3, 0, 2, 0, 0, 0, 2, 1, 3, 0, 5, 1, 0, 5, 2, 0, 0, 1, 2, 0, 7, 9,
    2, 1, 1, 2, 2, 5, 5, 3, 0, 0, 0, 2, 1, 1, 1, 3, 0, 0)))
_HUGO_PIN_FILES = ("netlify.toml", "vercel.json", ".gitlab-ci.yml", "wrangler.toml", "amplify.yml", ".tool-versions",
                   ".hugo-version", ".hugoversion")


def _hugo_read(path: Path) -> str:
    return read_text_any(path) if path.is_file() else ""


def _hugo_pin_values(repo_dir: Path):
    """Kok acik pinlerin ham (deger, dosya) ciftleri, oncelik sirasiyla."""
    files = [repo_dir / f for f in _HUGO_PIN_FILES]
    wf = repo_dir / ".github" / "workflows"
    if wf.is_dir():
        files += sorted(wf.glob("*.y*ml"))[:20]
    for f in files:
        text = _hugo_read(f)
        if f.name == ".tool-versions":
            values = re.findall(r"^hugo[ \t]+(?:extended_)?(\S+)", text, re.MULTILINE)
        elif f.name in (".hugo-version", ".hugoversion"):
            values = [text.strip().removeprefix("extended_")] if text.strip() else []
        else:
            values = _HUGO_PIN.findall(text)
        for value in values:
            yield value, f.name
    # hugo-extended paket surumu Hugo surumunun kendisidir (hugo-bin'in surumu degildir, sayilmaz)
    m = re.search(r'"hugo-extended"\s*:\s*"[~^=v ]*([^"\s]+)', _hugo_read(repo_dir / "package.json"))
    if m:
        yield m.group(1), "package.json"


def _hugo_config_ranges(repo_dir: Path):
    """config module.hugoVersion -> (min, max, dosya); deger yoksa None."""
    modules = [repo_dir / "config" / "_default" / f"module{e}" for e in _HUGO_CFG_EXTS]
    for f in _hugo_config_files(repo_dir) + [m for m in modules if m.is_file()]:
        text, found = _hugo_read(f), {}
        if f.suffix.lower() in (".toml", ".json"):
            try:
                if f.suffix.lower() == ".toml":
                    import tomllib
                    data = tomllib.loads(text)
                else:
                    data = json.loads(text)
            except ValueError:
                continue
            if f.stem != "module":
                data = data.get("module") if isinstance(data, dict) else None
            hv = data.get("hugoVersion") if isinstance(data, dict) else None
            if isinstance(hv, dict):
                found = {k: str(v) for k, v in hv.items() if k in ("min", "max") and v != ""}
        else:
            m = re.search(r"^([ \t]*)hugoVersion[ \t]*:(.*(?:\n\1[ \t]+.*)*)", text.replace("\r", ""), re.MULTILINE)
            if m:
                found = dict(re.findall(r"""\b(min|max)[ \t]*:[ \t]*["']?([^"'\s,#}]+)""", m.group(2)))
        if found:
            yield found.get("min"), found.get("max"), f.name


def _hugo_theme_minimums(repo_dir: Path):
    """theme.toml min_version: kok (tema reposu) ve yapilandirmada secilen themes/<ad>."""
    names = [n for f in _hugo_config_files(repo_dir) for n in _hugo_theme_values(f)]
    dirs = [repo_dir] + [repo_dir / "themes" / n for n in names if _safe_hugo_theme_name(n)]
    for d in dirs:
        m = re.search(r"""^[ \t]*min_version[ \t]*=[ \t]*["']?([^"'\s#]+)""", _hugo_read(d / "theme.toml"), re.MULTILINE)
        if m:
            yield m.group(1), None, "theme.toml"


def _hugo_requirement(repo_dir: Path) -> tuple:
    """(min metni|None, max metni|None, uyari|None). Yalniz dosya okur. Acik pinde min == max."""
    tiers = (((v, v, src) for v, src in _hugo_pin_values(repo_dir)),
             _hugo_config_ranges(repo_dir), _hugo_theme_minimums(repo_dir))
    for tier in tiers:
        bad = None
        for lo, hi, src in tier:
            values = [v for v in (lo, hi) if v is not None]
            # 'latest' ve CI degiskeni (${{ vars.X }}) surum bildirimi degildir
            if any(v.lower() == "latest" or v.startswith("$") for v in values):
                continue
            matches = [_HUGO_VERSION_TEXT.fullmatch(v) for v in values]
            if not all(matches):
                bad = bad or f"Fix #167: {src} Hugo sürümü okunamadı → varsayılan imaj korundu"
                continue
            return (lo and _HUGO_VERSION_TEXT.fullmatch(lo)[1], hi and _HUGO_VERSION_TEXT.fullmatch(hi)[1], None)
        if bad:
            return None, None, bad
    return None, None, None


def _hugo_declared_version(repo_dir: Path) -> Optional[str]:
    """Fix #143: kokte acikca pinlenen Hugo surumu (netlify/workflow/.hugo-version/...). 'latest' sayilmaz."""
    for value, _ in _hugo_pin_values(repo_dir):
        m = _HUGO_VERSION_TEXT.fullmatch(value)
        if m:
            return m[1]
    return None


def _hugo_ver(text: str) -> tuple:
    return tuple(int(x) for x in text.split("."))


def _hugo_covers(lo: Optional[str], hi: Optional[str], cur: tuple) -> bool:
    """Iki parcali sinir ('0.147') yalniz major.minor karsilastirir."""
    return ((lo is None or cur[:len(_hugo_ver(lo))] >= _hugo_ver(lo))
            and (hi is None or cur[:len(_hugo_ver(hi))] <= _hugo_ver(hi)))


def _hugo_tag(version: str) -> Optional[str]:
    """Yayimlanmis imaj etiketi ya da None."""
    major, minor, patch = (_hugo_ver(version) + (0,))[:3]
    top = _HUGO_PATCHES.get(minor)
    if major != 0 or top is None or patch > top or (minor == 111 and patch < 3) or (minor, patch) == (139, 1):
        return None
    prefix = "exts-" if (major, minor, patch) <= HUGO_LATEST_TAG else ""
    return f"hugomods/hugo:{prefix}{major}.{minor}.{patch}"


# Fix #220: hugomods'ta etiketi olmayan surumler icin resmi imaj (ghcr.io/gohugoio/hugo). 2026-12-23 'tags/list'
# aninda yayimlanmis v0.M.P etiketleri (minor -> yamalar). Varsayilan olarak extended derlenir (Dockerfile
# HUGO_BUILD_TAGS=extended; ayri -extended etiketi yok). v0.135'ten onceki surumler yok.
_HUGO_GHCR_PATCHES = {
    135: (0,), 136: (0, 1, 2, 3, 4, 5), 137: (0, 1), 138: (0,), 139: (0, 1, 2, 3, 4, 5), 140: (1, 2), 141: (0,),
    142: (0,), 143: (0, 1), 144: (0, 1, 2), 145: (0,), 146: (0, 1, 2, 3, 4, 6, 7),
    147: (0, 1, 3, 4, 5, 6, 7, 8, 9), 148: (0, 1, 2), 149: (1,), 150: (0, 1), 151: (0, 1, 2), 152: (0, 1, 2),
    153: (0, 1, 2, 3, 4, 5), 154: (0, 1, 2, 3, 4, 5), 155: (0, 1, 2, 3), 156: (0,), 157: (0,), 158: (0,),
    159: (0, 1, 2), 160: (0, 1), 161: (0, 1), 162: (0, 1), 163: (0, 1, 2, 3), 164: (0,), 165: (0,), 166: (0,),
    167: (0,), 168: (0,), 169: (0,), 170: (0, 1), 171: (0, 1, 2), 172: (0, 1, 2, 3, 4), 173: (0,),
}
HUGO_GHCR_IMAGE = "ghcr.io/gohugoio/hugo"


def _hugo_ghcr_tag(version: str) -> Optional[str]:
    """Fix #220: yayimlanmis resmi imaj etiketi ya da None. En yakin yama SECILMEZ: surum birebir yoksa None."""
    major, minor, patch = (_hugo_ver(version) + (0,))[:3]
    if major != 0 or patch not in _HUGO_GHCR_PATCHES.get(minor, ()):
        return None
    return f"{HUGO_GHCR_IMAGE}:v{major}.{minor}.{patch}"


def _hugo_image(repo_dir: Path) -> str:
    """Themes break on newer Hugo (removed template APIs): use the Hugo of the commit's era.

    Fix #143/#167: bildirilmis surum donemden once gelir; donem imaji bildirilen araligin icindeyse degismez,
    disindaysa bildirilen surumun etiketi (yayimlanmamissa donem imaji) kullanilir. Butun etiketler extended'dir.
    """
    from backend.services.env_manager import EnvManager
    year = int((EnvManager.repo_commit_date(repo_dir) or "9999")[:4])
    # shortcut: hugomods has no tags older than 0.111; pre-2023 sites may need klakegg/hugo (entrypoint differs)
    default, cur = "hugomods/hugo:exts", HUGO_LATEST_TAG
    if year <= 2022:
        default, cur = "hugomods/hugo:exts-0.111.3", (0, 111, 3)
    elif year == 2023:
        default, cur = "hugomods/hugo:exts-0.120.4", (0, 120, 4)
    lo, hi, _ = _hugo_requirement(repo_dir)
    if (lo is None and hi is None) or _hugo_covers(lo, hi, cur):
        return default
    wanted = lo if lo and cur < _hugo_ver(lo) else hi
    return _hugo_tag(wanted) or _hugo_ghcr_tag(wanted) or default  # Fix #220: hugomods yoksa resmi imaj


def _hugo_version_note(repo_dir: Path) -> Optional[str]:
    lo, hi, warning = _hugo_requirement(repo_dir)
    if (lo is None and hi is None) or _hugo_covers(lo, hi, HUGO_LATEST_TAG):
        return warning
    wanted = lo if lo and not _hugo_covers(lo, None, HUGO_LATEST_TAG) else hi
    if _hugo_tag(wanted) is None:
        if _hugo_ghcr_tag(wanted):
            return f"Fix #220: bildirilen Hugo {wanted} hugomods'ta yok → resmi imaj {_hugo_ghcr_tag(wanted)}"
        return f"Fix #167: bildirilen Hugo {wanted} için imaj etiketi yok → varsayılan imaj korundu"
    return f"Fix #167: bildirilen Hugo sürümü → {wanted}"


def _hugo_local_mismatch(repo_dir: Path) -> bool:
    """Surum bildirilmis ve kurulu `hugo` onu karsilamiyor (surumu okunamiyorsa da) -> konteyner yolu."""
    lo, hi, _ = _hugo_requirement(repo_dir)
    if lo is None and hi is None:
        return False
    try:
        out = subprocess.run([shutil.which("hugo"), "version"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    m = re.search(r"\bv(\d+\.\d+\.\d+)", out or "")
    return not (m and _hugo_covers(lo, hi, _hugo_ver(m[1])))


_RUBY_PIN = re.compile(r"^\s*ruby\s+['\"](\d+\.\d+(?:\.\d+)?)['\"]", re.MULTILINE)
_RUBY_VERSION_FILE = re.compile(r"^(?:ruby-)?(\d+\.\d+(?:\.\d+)?)\s*$")


# Fix #134: surum sabitlemeyen projeler icin varsayilan Ruby. Ruby 3.4 base64, bigdecimal, csv, mutex_m, drb vb.'yi
# varsayilan gem'den bundled gem'e cevirdi; eski Gemfile'lar (Jekyll 3.x: "cannot load such file -- base64") 3.4'te
# kirilir. 3.3 bu gem'leri hala varsayilan olarak getirir ve Rails 8 / Jekyll 4 ile de calisir.
RUBY_DEFAULT_IMAGE = "ruby:3.3"


def _ruby_image(repo_dir: Path) -> str:
    """Fix #115: Gemfile `ruby "x.y.z"` ya da .ruby-version sabitse ayni surumun resmi imaji kullanilir.

    Bundler, Gemfile'daki surumle calisan Ruby farkliysa kurulumu durdurur ("Your Ruby version is 3.4.13, but your
    Gemfile specified 3.4.10"). Yalniz tam surum (x.y ya da x.y.z) alinir; '~> 3.2' gibi araliklar ruby:3'te kalir.
    """
    gemfile = repo_dir / "Gemfile"
    if gemfile.exists():
        m = _RUBY_PIN.search(gemfile.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return f"ruby:{m.group(1)}"
    floor = _bundler_ruby_floor(repo_dir)
    rv = repo_dir / ".ruby-version"
    if rv.exists():
        m = _RUBY_VERSION_FILE.match(rv.read_text(encoding="utf-8", errors="ignore").strip())
        if m and _ver_tuple(m.group(1)) >= floor:
            return f"ruby:{m.group(1)}"
    # Fix #124: .ruby-version kilit dosyasindaki Bundler'a gore bayatsa (OregonDigital/OD2: 2.5.5, ama
    # BUNDLED WITH 2.6.8 Ruby >= 3.1 ister) repo'nun kendi Dockerfile'indaki ruby imaji, o da yoksa ruby:3.
    df = repo_dir / "Dockerfile"
    if df.is_file():
        m = re.search(r"^\s*FROM\s+(?:--\S+\s+)*(?:docker\.io/)?(?:library/)?ruby:(\d+\.\d+(?:\.\d+)?)",
                      read_text_any(df), re.MULTILINE | re.IGNORECASE)
        if m and _ver_tuple(m.group(1)) >= floor:
            return f"ruby:{m.group(1)}"
    gem_floor = _gemspec_ruby_floor(repo_dir)  # Fix #222
    if gem_floor and gem_floor > _ver_tuple(RUBY_DEFAULT_IMAGE.split(":")[1]):
        return f"ruby:{gem_floor[0]}.{gem_floor[1]}"
    return RUBY_DEFAULT_IMAGE


# Fix #222: gemspec `required_ruby_version = ">= 4.0"` (tek kisit, alt sinir) varsayilan imajdan yeniyse o imaj.
# seuros/jsonrpc-rails: "Because every version of jsonrpc-rails depends on Ruby >= 4.0 ... current Ruby version is
# = 3.3.14". Ust sinirli, cok kisitli, `~>` ya da degiskenli metinler okunmaz (varsayilan kalir). Bilinen en yeni
# yayin 4.0'dir (`docker manifest inspect ruby:4.0` mevcut); ondan yenisi icin etiket uydurulmaz.
_GEMSPEC_RUBY = re.compile(r"""required_ruby_version\s*=\s*(['"])\s*>=\s*(\d+)\.(\d+)(?:\.\d+)?\s*\1\s*$""",
                           re.MULTILINE)
_RUBY_NEWEST_KNOWN = (4, 0)


def _gemspec_ruby_floor(repo_dir: Path) -> Optional[tuple]:
    """(major, minor) alt siniri; yalniz kokteki tek *.gemspec ve Gemfile'daki `gemspec` yonergesi varsa, yoksa None."""
    gemfile = repo_dir / "Gemfile"
    specs = sorted(repo_dir.glob("*.gemspec"))
    if len(specs) != 1 or not gemfile.is_file():
        return None
    if not re.search(r"^\s*gemspec\b", read_text_any(gemfile), re.MULTILINE):
        return None
    found = _GEMSPEC_RUBY.findall(read_text_any(specs[0]))
    if len(found) != 1:
        return None
    floor = (int(found[0][1]), int(found[0][2]))
    return floor if floor <= _RUBY_NEWEST_KNOWN else None


# Bundler surumu -> calistigi en dusuk Ruby (rubygems.org bundler gemspec required_ruby_version)
_BUNDLER_MIN_RUBY = {(2, 4): (2, 6), (2, 5): (3, 0), (2, 6): (3, 1), (2, 7): (3, 2)}


def _ver_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def _bundler_ruby_floor(repo_dir: Path) -> tuple:
    lock = repo_dir / "Gemfile.lock"
    m = _BUNDLED_WITH.search(read_text_any(lock)) if lock.is_file() else None
    if not m:
        return (0,)
    bundler = (int(m.group(1)), int(m.group(2)))
    floors = [r for b, r in _BUNDLER_MIN_RUBY.items() if bundler >= b]
    return max(floors) if floors else (0,)


_JAVA_PINS = [re.compile(p) for p in (
    r"JavaLanguageVersion\.of\(\s*(\d+)\s*\)",
    r"jvmToolchain\(\s*(\d+)\s*\)",
    r"(?:source|target)Compatibility\s*=\s*(?:JavaVersion\.VERSION_(?:1_)?|['\"](?:1\.)?)(\d+)",
    r"<(?:java\.version|maven\.compiler\.release|maven\.compiler\.source|release)>\s*(?:1\.)?(\d+)\s*<",
)]
# Fix #185: maven-enforcer requireJavaVersion alt siniri (ornek `[25,)` ya da `25`); ust sinirli `(,25)` sayilmaz.
_JAVA_ENFORCER = re.compile(
    r"<requireJavaVersion>.*?<version>\s*[\[(]?\s*(?:1\.)?(\d+)(?:\.[\d.]*)?\s*[,<\]\)]?", re.DOTALL)
_JAVA_LTS = (8, 11, 17, 21, 25)
_JAVA_BUILD_FILES = (".gradle", ".kts", ".xml")
_JAVA_MAX_FILES = 400


_POM_PROPS_BLOCK = re.compile(r"<properties>(.*?)</properties>", re.DOTALL)
_POM_PROP = re.compile(r"<([\w.\-]+)>\s*([^<>]*?)\s*</\1>")
_POM_PLACEHOLDER = re.compile(r"\$\{([^}]+)\}")
_POM_PARENT = re.compile(r"<parent>(.*?)</parent>", re.DOTALL)
_ENFORCER_BLOCK = re.compile(r"<requireJavaVersion>(.*?)</requireJavaVersion>", re.DOTALL)
_ENFORCER_VERSION = re.compile(r"<version>\s*(.*?)\s*</version>", re.DOTALL)
_ENFORCER_FLOOR = re.compile(r"^[\[(]?\s*(?:1\.)?(\d+)")
_PARENT_MAX_DEPTH = 3
_PARENT_SKIP_GROUPS = ("org.springframework.boot",)


def _pom_tag(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}>\s*([^<>]*?)\s*</{tag}>", block)
    return m.group(1) if m else ""


def _fetch_parent_pom(group: str, artifact: str, version: str) -> str:
    """Fix #197: depoda olmayan parent POM'u Maven Central'dan oku (kisa zaman asimi; hata '' doner)."""
    try:
        from urllib.request import urlopen
        url = (f"https://repo1.maven.org/maven2/{group.replace('.', '/')}/{artifact}/{version}/"
               f"{artifact}-{version}.pom")
        with urlopen(url, timeout=4) as resp:  # noqa: S310 (sabit https adresi)
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _pom_props(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for block in _POM_PROPS_BLOCK.findall(text):
        props.update({k: v for k, v in _POM_PROP.findall(block)})
    return props


def _enforcer_floors(text: str, props: dict[str, str]) -> list[int]:
    """Fix #197: requireJavaVersion `<version>` degeri `${java.sdk.version}` gibi ozellik olabilir; coz."""
    floors: list[int] = []
    for block in _ENFORCER_BLOCK.findall(text):
        m = _ENFORCER_VERSION.search(block)
        if not m:
            continue
        value = m.group(1)
        for _ in range(3):
            value = _POM_PLACEHOLDER.sub(lambda g: props.get(g.group(1), g.group(0)), value)
        floor = _ENFORCER_FLOOR.match(value)
        if floor and 5 <= int(floor.group(1)) <= 40:
            floors.append(int(floor.group(1)))
    return floors


# Fix #221: surum ozellik zinciriyle verilen pin'ler (`<maven.compiler.release>${java.version}</...>`).
_POM_PIN_PLACEHOLDER = re.compile(
    r"<(?:java\.version|maven\.compiler\.release|maven\.compiler\.source|release)>\s*(\$\{[^}<>]+\})\s*<")


def _placeholder_pins(text: str, props: dict[str, str]) -> list[int]:
    """Fix #221: pin degeri ${...} ise YEREL pom ozelliklerinden (zincir, en cok 5 adim) cozulur; cozulemezse atlanir."""
    pins: list[int] = []
    for value in _POM_PIN_PLACEHOLDER.findall(text):
        for _ in range(5):
            value = _POM_PLACEHOLDER.sub(lambda g: props.get(g.group(1), g.group(0)), value)
        m = re.fullmatch(r"\s*(?:1\.)?(\d+)\s*", value)
        if m and 5 <= int(m.group(1)) <= 40:
            pins.append(int(m.group(1)))
    return pins


def _parent_enforcer_floors(texts: list[str], props: dict[str, str]) -> list[int]:
    """Fix #197: depoda bulunmayan parent POM zincirindeki requireJavaVersion alt siniri (anshar -> entur superpom).

    Yalniz enforcer kuralindan alinir; parent'in java.version/release degeri imaji degistirmez (Spring Boot
    parent'i atlanir), boylece parent'i olan diger projelerin komutu ayni kalir.
    """
    own = {_pom_tag(_POM_PARENT.sub("", t), "artifactId") for t in texts}
    floors: list[int] = []
    seen: set[tuple] = set()
    queue = [(t, 0) for t in texts]
    while queue:
        text, depth = queue.pop(0)
        m = _POM_PARENT.search(text)
        if not m or depth >= _PARENT_MAX_DEPTH:
            continue
        g, a, v = (_pom_tag(m.group(1), t) for t in ("groupId", "artifactId", "version"))
        key = (g, a, v)
        if not (g and a and v) or "$" in v or a in own or key in seen or g.startswith(_PARENT_SKIP_GROUPS):
            continue
        seen.add(key)
        parent = _fetch_parent_pom(g, a, v)
        if not parent:
            continue
        props = {**_pom_props(parent), **props}
        floors += _enforcer_floors(parent, props)
        queue.append((parent, depth + 1))
    return floors


def _java_version(repo_dir: Path) -> Optional[int]:
    """Fix #116: build dosyalarinda sabitlenen en yuksek Java surumu (toolchain, Compatibility, pom ozellikleri).

    Gradle toolchain'i cogu zaman kok build.gradle disinda (build-logic/, buildSrc/ convention eklentileri)
    tanimlanir; bu yuzden budamali tarama ile tum build dosyalarina bakilir.
    """
    found: list[int] = []
    poms: list[str] = []
    # Fix #221: sinir yalniz GERCEK build dosyalarini sayar (pom.xml, *.gradle, *.gradle.kts). Eskiden her .xml sayiliyordu:
    # geoserver-cloud'da geoserver_submodule/ altindaki ~2000 xml 400 siniri src/pom.xml'den once tuketiyordu.
    build_files = [
        path
        for path in iter_repo_files(repo_dir, _JAVA_BUILD_FILES, max_files=_JAVA_MAX_FILES * 25)
        if not (path.suffix == ".xml" and path.name != "pom.xml")
        and not (path.suffix == ".kts" and not path.name.endswith(".gradle.kts"))
    ]
    if len(build_files) > _JAVA_MAX_FILES:
        # Fix #298: sinir asiliyorsa kokten en yakin dosyalar once taranir (kararli siralama, dizin sirasi korunur).
        # Alfabetik gezinti derin bir alt modulun yuzlerce pom.xml'ini kok pom.xml'den once tuketiyordu.
        build_files.sort(key=lambda p: len(p.relative_to(repo_dir).parts))
        build_files = build_files[:_JAVA_MAX_FILES]
    for path in build_files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in _JAVA_PINS:
            found += [int(m) for m in pattern.findall(text) if 5 <= int(m) <= 40]
        if path.name == "pom.xml":
            found += [int(m) for m in _JAVA_ENFORCER.findall(text) if 5 <= int(m) <= 40]
            poms.append(text)
    if any("<requireJavaVersion>" in t or _POM_PIN_PLACEHOLDER.search(t) for t in poms):
        props: dict[str, str] = {}
        for t in poms:
            props.update(_pom_props(t))
        for t in poms:
            found += _enforcer_floors(t, props)
            found += _placeholder_pins(t, props)  # Fix #221: `<release>${my.jdk}</release>` -> yerel ozellik zinciri
    if poms and not found and any("<parent>" in t for t in poms):
        props = {}
        for t in poms:
            props.update(_pom_props(t))
        found += _parent_enforcer_floors(poms, props)
    return max(found) if found else None


def _jdk_tag(version: int) -> int:
    """Istenen surumu karsilayan en kucuk LTS JDK (resmi imajlar LTS etiketlerini uzun sure tutar)."""
    return next((v for v in _JAVA_LTS if v >= version), version)


def _java_image(repo_dir: Path, tool: str) -> str:
    """Fix #116: sabit Java surumune uygun imaj. Pin yoksa eski varsayilanlar korunur."""
    version = _java_version(repo_dir)
    if tool == "maven":
        return f"maven:3-eclipse-temurin-{_jdk_tag(version)}" if version else "maven:3-eclipse-temurin-21"
    if tool == "gradlew":
        # Wrapper kendi Gradle surumunu indirir; imajdan yalniz JDK gerekir.
        return f"eclipse-temurin:{_jdk_tag(version)}-jdk" if version else "gradle:8-jdk21"
    return f"gradle:jdk{_jdk_tag(version)}" if version else "gradle:8-jdk21"


# Fix #250: Gradle/Maven derlemesi kendi icinden `npm`/`node` calistiriyorsa (stapi: `:server:npmBuild` Exec gorevi)
# JDK imajinda Node yoktur ("Cannot run program npm"). Sinyal kesin olmali: Gradle'da commandLine/executable/args
# satirinda tirnakli npm|npx|node; Maven'da exec-maven-plugin <executable> ya da antrun <exec executable>.
# Node'u kendi indiren eklentiler (node-gradle, frontend-maven-plugin) varsa sinyal sayilmaz. Yalniz Docker yolunda,
# derlemeden once konteyner icinde nodejs+npm kurulur; ana makineye dokunulmaz.
# Fix #276: yazilmis gorev sinifi `new ProcessBuilder(['npm', ...])` ile calistirir (stapi NpmRunBuild; #250 yalniz Exec gorurdu).
_GRADLE_NODE_CALL = re.compile(
    r"""\b(?:commandLine|executable|args|ProcessBuilder)\b[^\n]*['"](?:npm|npx|node)(?:\.cmd)?['"]""")
_GRADLE_NODE_PLUGIN = re.compile(r"com\.github\.node-gradle|com\.moowork\.node|nodeVersion|nodeDownload")
_MAVEN_NODE_CALL = re.compile(
    r"""<executable>\s*(?:npm|npx|node)(?:\.cmd)?\s*</executable>|<exec\s[^>]*executable\s*=\s*["'](?:npm|npx|node)(?:\.cmd)?["']""")
JAVA_NODE_PRELUDE = container_node.prelude()
JAVA_NODE_NOTE = "Fix #250: Java derlemesi npm/node çağırıyor; konteynerde nodejs ve npm kurulur"


def _java_build_calls_node(repo_dir: Path) -> Optional[str]:
    """Java derlemesi dosyalarinda kesin npm/node cagrisi varsa dosya yolu (goreli), yoksa None."""
    scanned = 0
    for path in iter_repo_files(repo_dir, _JAVA_BUILD_FILES, max_files=_JAVA_MAX_FILES * 25):
        is_pom = path.name == "pom.xml"
        if path.suffix == ".xml" and not is_pom:
            continue
        if path.suffix == ".kts" and not path.name.endswith(".gradle.kts"):
            continue
        scanned += 1
        if scanned > _JAVA_MAX_FILES:
            break
        text = path.read_text(encoding="utf-8", errors="ignore")
        if is_pom:
            if _MAVEN_NODE_CALL.search(text) and "frontend-maven-plugin" not in text:
                return path.relative_to(repo_dir).as_posix()
            continue
        if _GRADLE_NODE_PLUGIN.search(text):
            continue
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("//"))
        if _GRADLE_NODE_CALL.search(code):
            return path.relative_to(repo_dir).as_posix()
    return None


# Fix #306: Gradle/Maven dosyasinda ACIKCA adi gecen (`workingDir './src/main/web'`, `<dir>web</dir>`) npm alt dizini
# node_modules'suz ve package.json'da kurulum betigi (`install*`) ya da lockfile varsa, derlemeden once orada `npm ci`
# (lockfile yoksa `npm install`) calisir; aksi halde `npm run build-prod` bagimlilik araci bulamaz (exit 127, stapi).
_GRADLE_QUOTED_PATH = re.compile(r"""['"](?:\./)?([\w.@-]+(?:/[\w.@-]+)*)/?['"]""")
_MAVEN_DIR_REF = re.compile(
    r"""<(?:dir|workingDirectory|directory)>\s*([\w./@-]+?)\s*</(?:dir|workingDirectory|directory)>"""
    r"""|\b(?:dir|workingDirectory)\s*=\s*["']([\w./@-]+?)["']""")
_NPM_LOCKFILES = ("package-lock.json", "npm-shrinkwrap.json")
_JAVA_NPM_DIRS_MAX = 3


def _java_npm_install_dirs(repo_dir: Path) -> list[tuple[str, str]]:
    """[(repo-goreli dizin, `npm ci` | `npm install`)]: yalniz build dosyasinda adi gecen, bagimliligi kurulmamis dizinler."""
    root = repo_dir.resolve()
    found: dict[str, str] = {}
    scanned = 0
    for path in iter_repo_files(repo_dir, _JAVA_BUILD_FILES, max_files=_JAVA_MAX_FILES * 25):
        is_pom = path.name == "pom.xml"
        if (path.suffix == ".xml" and not is_pom) or (path.suffix == ".kts" and not path.name.endswith(".gradle.kts")):
            continue
        scanned += 1
        if scanned > _JAVA_MAX_FILES:
            break
        text = path.read_text(encoding="utf-8", errors="ignore")
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("//"))
        refs = [m.group(1) or m.group(2) for m in _MAVEN_DIR_REF.finditer(code)] if is_pom \
            else _GRADLE_QUOTED_PATH.findall(code)
        for ref in refs:
            ref = ref.removeprefix("./")
            if not ref or any(part in ("", ".", "..", "node_modules") or part.startswith(".") for part in ref.split("/")):
                continue
            for base in (path.parent, repo_dir):
                cand = (base / ref).resolve()
                try:
                    rel = cand.relative_to(root).as_posix()
                except ValueError:
                    continue
                pkg = cand / "package.json"
                if not rel or rel == "." or not pkg.is_file():
                    continue
                if (cand / "node_modules").exists() or rel in found:
                    break
                try:
                    scripts = (json.loads(read_text_any(pkg)) or {}).get("scripts")
                except (OSError, ValueError, AttributeError):
                    scripts = None
                has_install = isinstance(scripts, dict) and any(str(k).startswith("install") for k in scripts)
                has_lock = any((cand / lock).is_file() for lock in _NPM_LOCKFILES)
                if has_install or has_lock:
                    found[rel] = "npm ci" if has_lock else "npm install"
                break
    return sorted(found.items())[:_JAVA_NPM_DIRS_MAX]


def _java_node_extras(repo_dir: Path) -> dict:
    """Fix #250: kesin npm/node sinyali varsa {docker_pre, note}; yoksa bos (plan eskisiyle birebir ayni)."""
    src = _java_build_calls_node(repo_dir)
    if not src:
        return {}
    pre, note = JAVA_NODE_PRELUDE, f"{JAVA_NODE_NOTE} ({src})"
    dirs = _java_npm_install_dirs(repo_dir)  # Fix #306
    if dirs:
        installs = "; ".join(
            f"(cd {shlex.quote(rel)} && {cmd} || echo 'UYARI: {cmd} basarisiz ({rel}), derlemeye devam ediliyor')"
            for rel, cmd in dirs)
        # Fix #318/#783: Angular CLI 22 apt'nin eski Node'unda sessizce exit 3 verir (stapi); surumu arayuz klasoru belirler
        pre = container_node.prelude(container_node.major_for(repo_dir / dirs[0][0]))
        pre = f"{pre}; {installs}"
        note += "; Fix #306: derlemeden önce " + ", ".join(f"{rel}: {cmd}" for rel, cmd in dirs)
    return {"docker_pre": pre, "note": note}


_SPRING_NO_WEB = re.compile(r"^\s*spring\.main\.web-application-type\s*[=:]\s*none\s*$", re.MULTILINE | re.IGNORECASE)
_SPRING_PORT_PROP = re.compile(r"^\s*([A-Za-z][\w.-]*\.port)\s*[=:]\s*(\d{4,5})\s*$", re.MULTILINE)
_SPRING_PORT_SKIP = ("server.", "management.", "spring.", "debug", "jmx", "proxy", "ssl", "mail", "smtp", "redis", "kafka",
                     "datasource", "hazelcast", "jdbc", "mongo", "rabbit", "ldap", "database")


def _spring_headless_listen_port(repo_dir: Path) -> Optional[int]:
    """Fix #279: Spring Boot web-application-type=none + application.properties'te TEK ozel `<anahtar>.port` literali.

    entur/anshar: `spring.main.web-application-type=none`, `anshar.incoming.port = 8012`; Camel/Jetty `0.0.0.0:8012`
    uzerinde dinler, `--server.port` yok sayilir (log: "Started oejs.ServerConnector ... {0.0.0.0:8012}"), saglik
    kontrolu bos istenen portu bekleyip `listens_elsewhere` olur. Dinleme portu o literaldir (health_port). Web
    olmayan modda degilse, birden cok aday varsa ya da anahtar veritabani/onbellek/yonetim gibi gorunuyorsa None."""
    f = repo_dir / "src" / "main" / "resources" / "application.properties"
    if not f.is_file():
        return None
    text = read_text_any(f)
    if not _SPRING_NO_WEB.search(text):
        return None
    ports: set[int] = set()
    for key, val in _SPRING_PORT_PROP.findall(text):
        k = key.lower()
        if any(k.startswith(x) or x in k for x in _SPRING_PORT_SKIP):
            continue
        if 1024 <= int(val) <= 65535:
            ports.add(int(val))
    return next(iter(ports)) if len(ports) == 1 else None


def _spring_headless_extras(repo_dir: Path) -> dict:
    port = _spring_headless_listen_port(repo_dir)
    if not port:
        return {}
    return {"health_port": port, "health_note": f"Fix #279: web-application-type=none; uygulama application.properties'teki sabit :{port} portunda dinler"}


_BUNDLED_WITH = re.compile(r"^BUNDLED WITH\s*\n\s+(\d+)\.(\d+)\.(\d+)", re.MULTILINE)


_DB_ADAPTER = re.compile(r"^\s*adapter:\s*(\S+)", re.MULTILINE)
_LOCK_RAILS = re.compile(r"^    rails \((\d+)\.", re.MULTILINE)


_DEV_BLOCK = re.compile(r"^development:[^\n]*\n((?:[ \t]+[^\n]*\n|[ \t]*\n)*)", re.MULTILINE)


def _dev_block_is_sqlite(text: str) -> bool:
    """Fix #445: `development` blogu kendi adaptorunu acikca (ERB'siz) ve yalniz sqlite3 olarak bildiriyor mu.
    manyfold3d/manyfold: ortak blok ERB ile postgresql, development `adapter: sqlite3`; db:prepare hic eklenmiyordu."""
    block = _DEV_BLOCK.search(text + "\n")
    return bool(block) and {a.strip("'\"") for a in _DB_ADAPTER.findall(block.group(1))} == {"sqlite3"}


def _rails_sqlite_prepare(repo_dir: Path, db: Optional[Path] = None) -> bool:
    """Fix #130: tum veritabanlari SQLite (yerel dosya) olan Rails >= 6 uygulamasinda sunucudan once db:prepare.

    sh1nj1/collavre (ActiveRecord::PendingMigrationError) ve ilkertoklu/rokapi (solid_queue tablolari yok) sunucu
    ayaga kalktigi halde her istege 500 dondu. db:prepare veritabanini olusturur, semayi yukler ve gocleri calistirir;
    SQLite'ta dis servis gerektirmez. PostgreSQL/MySQL ya da ERB ile secilen adaptorde dokunulmaz.
    """
    db = db or repo_dir / "config" / "database.yml"  # Fix #270: a database.yml.sample/.example template may be passed
    if not db.is_file():
        return False
    text = read_text_any(db)
    adapters = {a.strip("'\"") for a in _DB_ADAPTER.findall(text)}
    literal = {a for a in adapters if not a.startswith("<%")}
    # ERB ile secilen adaptor (collavre: DATABASE_URL bossa "sqlite3") yalniz varsayilan sqlite3 ise kabul edilir
    has_erb = len(literal) < len(adapters)
    dev_sqlite = _dev_block_is_sqlite(text)
    if not dev_sqlite and (not adapters or literal - {"sqlite3"}):
        return False
    if not dev_sqlite and has_erb and '"sqlite3"' not in text and "'sqlite3'" not in text:
        return False
    lock = repo_dir / "Gemfile.lock"
    m = _LOCK_RAILS.search(read_text_any(lock)) if lock.is_file() else None
    return m is None or int(m.group(1)) >= 6  # db:prepare Rails 6.0 ile geldi


_SERVER_DB_ADAPTERS = {"postgresql", "postgis", "mysql2", "trilogy", "mysql"}


def _rails_server_db_prepare(repo_dir: Path) -> bool:
    """Fix #238: sunucu tabanli (PostgreSQL/MySQL) Rails >= 6 uygulamasinda, deposunun compose dosyasi yan servis
    kuruyorsa sunucudan once db:prepare. osem (NoDatabaseError osem_development), OD2 (database "development" does
    not exist) ve TeSS (CheckPending: bekleyen goc) sunucu ayakta, veritabani bos oldugu icin her istege 500 verdi.
    Yan servis yoksa (veritabani zaten erisilemez) ya da ERB ile secilen adaptorde dokunulmaz."""
    from backend.services import sidecars
    db = repo_dir / "config" / "database.yml"
    if not db.is_file() or not sidecars.infra_services(repo_dir):
        return False
    adapters = {a.strip("'\"") for a in _DB_ADAPTER.findall(read_text_any(db))}
    if not adapters & _SERVER_DB_ADAPTERS:
        return False
    lock = repo_dir / "Gemfile.lock"
    m = _LOCK_RAILS.search(read_text_any(lock)) if lock.is_file() else None
    return m is None or int(m.group(1)) >= 6


def _rails_database_template(repo_dir: Path) -> Optional[str]:
    """Fix #270: config/database.yml yoksa ve TEK kesin sablon (database.yml.sample / .example) varsa adi; yoksa/belirsizse None.

    lobsters/lobsters: database.yml gitignored, depoda yalniz database.yml.sample var; plan kurulurken dosya henuz
    olmadigindan #130 db:prepare'i eklemiyor ve sunucu 'schema_migrations already exists' ile HTTP 500 veriyordu."""
    if (repo_dir / "config" / "database.yml").exists():
        return None
    found = [n for n in ("database.yml.sample", "database.yml.example") if (repo_dir / "config" / n).is_file()]
    return found[0] if len(found) == 1 else None


_DUMMY_APP_PATH = re.compile(r"APP_PATH\s*=\s*File\.expand_path\(\s*['\"]\.\./([\w./-]*dummy)/config/application\.rb['\"]")


def _rails_engine_dummy_prepare(repo_dir: Path) -> bool:
    """Fix #270: kokte Rails uygulamasi olmayan motor (bin/rails APP_PATH = <...>/dummy/config/application.rb) dummy
    uygulamanin config/database.yml'ine sahipse sunucudan once db:prepare. Rails.root dummy oldugundan komut
    motor binstub'i uzerinden dummy veritabanini hazirlar (AlchemyCMS/alchemy_cms: 17 bekleyen goc -> HTTP 500)."""
    binstub = repo_dir / "bin" / "rails"
    if not binstub.is_file() or (repo_dir / "config" / "application.rb").exists():
        return False
    m = _DUMMY_APP_PATH.search(read_text_any(binstub))
    if not m or not (repo_dir / m.group(1) / "config" / "database.yml").is_file():
        return False
    lock = repo_dir / "Gemfile.lock"
    lm = _LOCK_RAILS.search(read_text_any(lock)) if lock.is_file() else None
    return lm is None or int(lm.group(1)) >= 6


# db:prepare basarisiz olursa sunucu yine baslar: davranis onceki haliyle (hicbir sey hazirlanmamis) ayni kalir
RAILS_SERVER_DB_PREPARE = "(bundle exec rails db:prepare || echo 'UYARI: db:prepare basarisiz, sunucu yine de baslatiliyor')"
# Fix #289: motor binstub'inda `rails db:prepare` tanimli degildir (`Unrecognized command "db:prepare"`, yalniz db:create/db:migrate
# sarmalayicilari vardir); dummy veritabani `db:migrate` ile (SQLite dosyasini da olusturur) hazirlanir. Basarisizlik yine yalniz uyarir.
RAILS_ENGINE_DB_MIGRATE = "(bundle exec rails db:migrate || echo 'UYARI: db:migrate basarisiz, sunucu yine de baslatiliyor')"


_LARAVEL_SQLITE_DB = re.compile(r"^DB_CONNECTION=['\"]?sqlite['\"]?\s*$", re.MULTILINE)
_LARAVEL_CUSTOM_DB_FILE = re.compile(r"^DB_DATABASE=\S", re.MULTILINE)  # active (uncommented) custom path -> ambiguous
_LARAVEL_SERVER_DB = re.compile(r"^DB_CONNECTION=['\"]?(mysql|mariadb|pgsql)['\"]?\s*$", re.MULTILINE)


_LARAVEL_SCHEMA_CLIENT_PKG = {"mysql": "mariadb-client", "mariadb": "mariadb-client", "pgsql": "postgresql-client"}


def _laravel_schema_client_step(repo_dir: Path, env_text: str) -> Optional[str]:
    """Fix #346: Laravel loads `database/schema/<driver>-schema.sql` with the database's own command-line client
    (`mariadb` / `mysql` / `psql`), which the official php:X-cli image lacks: RAWeb's `artisan migrate` died with
    `sh: 1: mariadb: not found` (ProcessFailedException) and every request hit `Table 'sessions' doesn't exist`.
    When the active driver has such a dump the client package is installed in the container first (a failed apt
    only warns). No dump for the driver -> None, the plan stays as before."""
    m = _LARAVEL_SERVER_DB.search(env_text)
    from backend.services import laravel_db_sidecar
    driver = m.group(1) if m else laravel_db_sidecar.implicit_driver(repo_dir)  # Fix #493
    if not driver:
        return None
    schema = repo_dir / "database" / "schema"
    try:
        has_dump = any(f.is_file() for f in schema.glob(f"{driver}-schema.*"))
    except OSError:
        has_dump = False
    pkg = _LARAVEL_SCHEMA_CLIENT_PKG.get(driver)
    if not (has_dump and pkg):
        return None
    # Fix #360: Debian trixie'nin mariadb-client 11.8'i TLS'yi varsayilan ISTER; Runner'in kurdugu yerel yan servis TLS
    # sunmaz (RAWeb: `ERROR 2026 (HY000): TLS/SSL error: SSL is required, but the server does not support it`, dump
    # yuklenmedi, `sessions` tablosu yok). Yalniz bu kapsayicidaki istemci icin `[client] skip-ssl` yazilir.
    no_tls = " && printf '[client]\\nskip-ssl\\n' > $HOME/.my.cnf" if pkg == "mariadb-client" else ""
    return (f"(apt-get update && apt-get install -y --no-install-recommends {pkg}{no_tls}"
            f" || echo 'UYARI: {pkg} kurulamadi, migrate yine de deneniyor')")


def _laravel_prepare(repo_dir: Path) -> list[str]:
    """Fix #239: Laravel icin sunucudan once bir kez hazirlik komutlari (sirali kabuk adimlari).

    OpenDominion: .env.example'da APP_KEY bos ve veritabani (mariadb, compose'ta) bos oldugu icin her istek HTTP 500.
    - APP_KEY bossa `key:generate --force` (Fix #297: calisma zamani grep korumasi yok; dolu anahtar plan asamasinda adimi hic eklemez), .env yoksa .env.example kopyalanir.
    - DB_CONNECTION mysql/mariadb/pgsql ve compose yan servis kuruyorsa `migrate --force`; basarisizlik yalniz uyarir.
    - Fix #267: DB_CONNECTION=sqlite ve database/database.sqlite yoksa dosyayi olusturup bir kez `migrate --force`."""
    from backend.services import sidecars
    env_file, template = repo_dir / ".env", repo_dir / ".env.example"
    source = env_file if env_file.is_file() else template
    if not source.is_file():
        return []
    text = read_text_any(source)
    steps: list[str] = []
    if re.search(r"^APP_KEY=\s*$", text, re.MULTILINE):
        if not env_file.is_file():
            steps.append("([ -f .env ] || cp .env.example .env)")
        # Fix #297: the step exists only because the key is empty in the file read above, so no runtime grep guard
        # (trial 913c86b: statamic/reviactyl kept `APP_KEY=` and MissingAppKeyException, no "key set" line in any log).
        steps.append("(php artisan key:generate --force || echo 'UYARI: key:generate basarisiz, sunucu yine de baslatiliyor')")
        # Fix #615: composer betigi `config:cache` kosmussa onbellekte bos APP_KEY kalir ve .env okunmaz (eusonlito/GPS-Tracker)
        steps.append("(php artisan config:clear || echo 'UYARI: config:clear basarisiz, sunucu yine de baslatiliyor')")
    from backend.services import laravel_db_sidecar
    server_db = _LARAVEL_SERVER_DB.search(text) or laravel_db_sidecar.implicit_driver(repo_dir)  # Fix #493
    if server_db and sidecars.infra_services(repo_dir):
        client = _laravel_schema_client_step(repo_dir, text)
        if client:  # Fix #346
            steps.append(client)
        steps.append("(php artisan migrate --force || echo 'UYARI: migrate basarisiz, sunucu yine de baslatiliyor')")
        from backend.services import laravel_seed  # Fix #684
        driver = server_db if isinstance(server_db, str) else server_db.group(1)
        seed = laravel_seed.step(repo_dir, driver, sidecars.read_dotenv(source))
        if seed:
            steps.append(seed)
    if (_LARAVEL_SQLITE_DB.search(text) and not _LARAVEL_CUSTOM_DB_FILE.search(text)
            and not (repo_dir / "database" / "database.sqlite").exists()):
        # Fix #267: gitignored default SQLite file is absent in a fresh clone -> every DB request is HTTP 500
        # (liberusoftware/project-real-estate-laravel-php-filament). Create it and migrate once; an existing file is left alone.
        steps.append("([ -f database/database.sqlite ] || (mkdir -p database && touch database/database.sqlite && "
                     "(php artisan migrate --force || echo 'UYARI: migrate basarisiz, sunucu yine de baslatiliyor')))")
    return steps


_LARAVEL_LOG_CHANNEL = re.compile(r"^LOG_CHANNEL=['\"]?([A-Za-z0-9_-]*)['\"]?\s*(?:#.*)?$", re.MULTILINE)
_LARAVEL_FILE_CHANNELS = frozenset({"", "stack", "single", "daily"})  # channels that write storage/logs/*.log


def laravel_log_env(repo_dir: Path) -> tuple[str, ...]:
    """Fix #274: ("LOG_CHANNEL=stderr",) so a Laravel container shows its exception on stderr, else ().

    statamic/statamic and reviactyl/panel answer HTTP 500 and the trial log had no cause: the stack trace went to
    storage/logs/laravel.log inside the bind mount (LOG_CHANNEL=stack / daily in .env.example). A real environment
    variable wins over .env, so the trace now lands in the container log. Only applied when the .env (or .env.example)
    has no LOG_CHANNEL or a file-based one, and the project's own config/logging.php (if any) defines a `stderr` channel;
    APP_DEBUG, APP_ENV and authentication are not touched."""
    source = next((f for f in (repo_dir / ".env", repo_dir / ".env.example") if f.is_file()), None)
    text = read_text_any(source) if source else ""
    m = _LARAVEL_LOG_CHANNEL.search(text)
    if m and m.group(1).lower() not in _LARAVEL_FILE_CHANNELS:
        return ()
    if re.search(r"^LOG_CHANNEL=", text, re.MULTILINE) and not m:
        return ()  # unparsable value: leave it alone
    logging_cfg = repo_dir / "config" / "logging.php"
    if logging_cfg.is_file() and not re.search(r"""['"]stderr['"]\s*=>""", read_text_any(logging_cfg)):
        return ()
    return ("LOG_CHANNEL=stderr",)


_LARAVEL_SERVE_TAIL = re.compile(r"(php artisan serve --host=0\.0\.0\.0 --port=\d+)\s*$")


def laravel_serve_keep_env(run: str) -> str:
    """Fix #296: `php artisan serve` forwards only a few variables to the PHP server it spawns when a .env exists
    (ServeCommand drops every other $_ENV entry so .env edits can reload), so `docker run -e LOG_CHANNEL=stderr`
    (Fix #274), CACHE_STORE (#285) and sidecar DB settings never reached the request handler: statamic/statamic and
    reviactyl/panel kept writing storage/logs/laravel.log. `--no-reload` passes the whole environment through; it exists
    since Laravel 8, so it is added only when `serve --help` lists it, else the command is unchanged."""
    m = _LARAVEL_SERVE_TAIL.search(run)
    if not m:
        return run
    serve = m.group(1)
    guard = "php artisan serve --help 2>/dev/null | grep -q -e --no-reload"
    return f"{run[:m.start()]}(if {guard}; then {serve} --no-reload; else {serve}; fi)"


_LARAVEL_CACHE_DB = re.compile(r"^CACHE_(?:STORE|DRIVER)=['\"]?database['\"]?\s*(?:#.*)?$", re.MULTILINE)
_LARAVEL_CACHE_TABLE = re.compile(r"""Schema::create\(\s*['"]cache['"]""")
_SKIP_MIGRATION_DIRS = frozenset({"vendor", "node_modules", ".git"})


def laravel_cache_env(repo_dir: Path) -> tuple[str, ...]:
    """Fix #285: ("CACHE_STORE=array",) when the cache store is `database` but no migration creates the `cache` table.

    liberusoftware/project-real-estate-laravel-php-filament: .env.example has CACHE_STORE=database and the repo ships no
    `cache` table migration, so the roles migration's `Cache::forget()` fails with "no such table: cache" (migrate
    stopped at 2024_02_21_190705_create_permission_tables, telescope_entries never created, every request HTTP 500;
    Fix #267 had created the file and run migrate, so it is not that rule's condition). A real environment variable wins
    over .env, so migrate and the server use an in-memory cache. Only applied when .env (or .env.example) selects the
    database cache store AND no migration under the repo (vendor excluded) creates a `cache` table; the DB driver,
    APP_KEY and authentication are not touched. Projects with the standard cache migration get ()."""
    source = next((f for f in (repo_dir / ".env", repo_dir / ".env.example") if f.is_file()), None)
    if source is None or not _LARAVEL_CACHE_DB.search(read_text_any(source)):
        return ()
    for path in repo_dir.rglob("*.php"):
        rel = path.relative_to(repo_dir).parts
        if path.parent.name != "migrations" or _SKIP_MIGRATION_DIRS.intersection(rel):
            continue
        if _LARAVEL_CACHE_TABLE.search(read_text_any(path)):
            return ()
    return ("CACHE_STORE=array",)


def _jekyll_theme(repo_dir: Path, gemfile: str) -> bool:
    """Fix #133: Jekyll temasi Jekyll'i Gemfile'da degil gemspec'te bildirir (ItsPatrq/minimal-music-project:
    Gemfile = 'gemspec' + jekyll-* eklentileri). _config.yml varken gemspec Jekyll'e bagimliysa ya da Gemfile
    jekyll- eklentisi iceriyorsa site Jekyll'dir; aksi halde 'bundle exec rackup' denenip 'rackup' bulunamiyordu.
    """
    if not (repo_dir / "_config.yml").is_file():
        return False
    if re.search(r"""^\s*gem\s+["']jekyll-""", gemfile, re.MULTILINE):
        return True
    return any(re.search(r"""add_(?:runtime_)?dependency\s*\(?\s*["']jekyll["']""", read_text_any(g))
               for g in sorted(repo_dir.glob("*.gemspec"))[:5])


_IMAGE_BUNDLER = {(2, 7): (2, 1), (3, 0): (2, 2)}  # resmi ruby imajlariyla gelen Bundler
_LOCK_PLATFORMS = re.compile(r"^PLATFORMS\r?\n((?:[ \t]+\S+\r?\n)+)", re.MULTILINE)


def _bundle_install(repo_dir: Path, image: str) -> str:
    """Fix #120: Ruby < 2.7 imajlari Bundler 1.x ile gelir; Gemfile.lock 'BUNDLED WITH 2.x' ise o surum once kurulur.

    Aksi halde 'You must use Bundler 2 or greater with this lockfile' hatasi alinir. Komut konteyner icinde calisir.
    """
    lock = repo_dir / "Gemfile.lock"
    m = _BUNDLED_WITH.search(read_text_any(lock)) if lock.is_file() else None
    ver = re.match(r"ruby:(\d+)\.(\d+)", image)
    if not m or int(m.group(1)) < 2 or not ver:
        return "bundle install"
    ruby, locked = (int(ver.group(1)), int(ver.group(2))), ".".join(m.groups())
    if ruby < (2, 7):
        return f"gem install bundler -v {locked} --no-document && bundle install"
    # Fix #446: Bundler kilitteki surume ancak 2.3 (Ruby 3.1) ile kendisi gecer; Ruby 2.7/3.0 imajindaki 2.1/2.2 yeni kilitte
    # yanlis platform gem'i secer. Kilit yalniz `ruby` platformuysa Ruby < 3'te ikili gem'ler (ffi >= 3.0) hic uymaz.
    parts = []
    if ruby in _IMAGE_BUNDLER and (int(m.group(1)), int(m.group(2))) > _IMAGE_BUNDLER[ruby]:
        parts.append(f"(gem install bundler -v {locked} --no-document"
                     f" || echo 'UYARI: Bundler {locked} kurulamadi, imajdaki surumle devam ediliyor')")
    platforms = _LOCK_PLATFORMS.search(read_text_any(lock))
    if ruby < (3, 0) and platforms and platforms.group(1).split() == ["ruby"]:
        parts.append("export BUNDLE_FORCE_RUBY_PLATFORM=true")
    return "; ".join([*parts, "bundle install"])


# Fix #149: bu gem'ler Linux sistem kutuphanesi ister; resmi ruby imajinda yoktur. Paket adlari bookworm ve trixie'de
# ortak olmali (libvips42 / libvips42t64 gibi t64 gecisinden etkilenen calisma zamani adlari kullanilmaz); -dev
# paketleri dogru calisma zamani kutuphanesini bagimlilik olarak ceker. Tek gecersiz ad butun apt komutunu dusurur.
RUBY_GEM_APT_PACKAGES = {
    "ruby-vips": "libvips-dev",          # vips.so.42 (lylo/pagecord, yshmarov/moneygun, lobsters, alchemy_cms ...)
    "ffi-libarchive": "libarchive-dev",  # libarchive.so.13 (manyfold3d/manyfold)
    "libarchive": "libarchive-dev",
    # Fix #873: rroonga yerel uzantisi groonga >= 12.0.2 ister; pkg-config bulamayinca kaynaktan derlemeye calisir ve
    # `configuring... failed` ile duser (myokoym/aozorasearch cbbe641.log:190-194). bookworm'da libgroonga-dev 13.0.0 var
    # (resmi ruby:3.3 imaji bookworm). Yeni yerel uzantili gem icin yalniz bu tabloya satir eklenir.
    "rroonga": "libgroonga-dev",
    "execjs": "nodejs",                  # 'Could not find a JavaScript runtime' (ElixirTeSS/TeSS, openSUSE/osem)
}
_EMBEDDED_JS_GEMS = ("mini_racer", "therubyracer", "duktape", "therubyrhino")
WEBRICK_VERSION = "1.9.1"
WEBRICK_DIR = "/opt/rr_webrick"  # /app disinda: kullanicinin Gemfile'i ve klasoru degismez


def _lock_has_gem(lock_text: str, *names: str) -> bool:
    """Gemfile.lock'ta gem girdisi tam 4 bosluklu satirdir (`    ad (surum)`); 6 bosluklu bagimlilik satirlari sayilmaz."""
    if not lock_text or not names:
        return False
    alt = "|".join(re.escape(n) for n in names)
    return re.search(rf"^ {{4}}(?:{alt}) \(", lock_text, re.MULTILINE | re.IGNORECASE) is not None


def _gem_declared(repo_dir: Path, gemfile: str, *names: str) -> bool:
    lock = repo_dir / "Gemfile.lock"
    return _has_gem(gemfile, *names) or (lock.is_file() and _lock_has_gem(read_text_any(lock), *names))


def _ruby_apt_packages(repo_dir: Path, gemfile: str) -> list:
    """Fix #149: Gemfile ya da Gemfile.lock'taki gemlerin istedigi Debian paketleri (sirali, tekrarsiz)."""
    pkgs = set()
    for gem, pkg in RUBY_GEM_APT_PACKAGES.items():
        if gem == "execjs" and _gem_declared(repo_dir, gemfile, *_EMBEDDED_JS_GEMS):
            continue  # gomulu JS calisma zamani (mini_racer ...) varsa nodejs gerekmez
        if _gem_declared(repo_dir, gemfile, gem):
            pkgs.add(pkg)
    return sorted(pkgs)


def _rails_js_build_cmd(repo_dir: Path, gemfile: str) -> Optional[str]:
    """Fix #219, Fix #444: JS/CSS kurulum ve derlemesi (rails_js); Node'u kendisi kurar, apt paketi gerekmez."""
    from backend.services import rails_js
    def has_gem(*names: str) -> bool:
        return _gem_declared(repo_dir, gemfile, *names)
    steps = (rails_js.js_build_command(repo_dir, has_gem), rails_js.tailwind_command(repo_dir, has_gem))  # Fix #773
    return " && ".join(s for s in steps if s) or None


def _jekyll_needs_webrick(repo_dir: Path, gemfile: str, image: str) -> bool:
    """Fix #149: Ruby >= 3'te webrick varsayilan gem degildir; Jekyll < 4.3 onu bagimlilik olarak getirmez
    (Mabbs/mabbs.github.io: 'cannot load such file -- webrick'). Kilitte jekyll surumu varsa ona bakilir; kilit
    yoksa github-pages (Jekyll 3.x sabitler) ya da Gemfile'da 2.x/3.x isaret eden jekyll kisiti webrick gerektirir."""
    m = re.match(r"ruby:(\d+)", image)
    if not m or int(m.group(1)) < 3 or _gem_declared(repo_dir, gemfile, "webrick"):
        return False
    lock = repo_dir / "Gemfile.lock"
    if lock.is_file():
        jm = re.search(r"^ {4}jekyll \((\d+)\.(\d+)", read_text_any(lock), re.MULTILINE)
        if jm:
            return (int(jm.group(1)), int(jm.group(2))) < (4, 3)
    if _has_gem(gemfile, "github-pages"):
        return True
    jl = re.search(r"""^\s*gem\s+["']jekyll["']\s*,\s*["'][~<>=\s]*([23])\.""", gemfile, re.MULTILINE)
    return jl is not None


# Fix #265: eklentinin YUKLENIRKEN kaynak dizine yazdigi, .gitignore'lu cikti dizini (endoflife-date/endoflife.date:
# _plugins/generate-api-v0.rb `API_DIR = 'api'` + mkdir_p/File.open, dosyanin son satiri `process_all_files()` ile
# eklenti yuklenirken calisir; create-icalendar-files.rb `CALENDAR_DIR = 'calendar'`; ikisi de .gitignore'da) Jekyll
# okuyucusunca kaynak dosya sanilir: `has_yaml_header?` listelenen api/samsung-mobile/galaxy-j2.json'u acamaz (ENOENT).
# Uretici zaten Jekyll acilirken calistigi icin onu once calistirmak bir sey degistirmez; bunun yerine konteynerde
# (/tmp, depo dosyasi yazilmaz/silinmez) ek bir yapilandirma uretilip `--config _config.yml,<ek>` ile bu dizinler
# `exclude` edilir. `exclude` listeleri birlesmez, degistirilir: deponun mevcut exclude girdileri aynen tasinir.
# Her kosul kesin olmali (aksi halde None -> komut eskisiyle ayni): _config.yml var, exclude'u tanidik bicimde
# okunur, .gitignore'daki ust dizin adi _plugins/*.rb icinde tirnakli sabit olarak gecer ve ayni dosyada yazma cagrisi var.
JEKYLL_EXCLUDE_FILE = "/tmp/rr_jekyll_exclude.yml"
_JEKYLL_EXCLUDE_ITEM = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_./*-]*$")
_JEKYLL_KNOWN_OUT = {"_site", "vendor", "node_modules", "bin", "build", "dist", "coverage", "tmp", "log", "logs"}
_RUBY_WRITE = re.compile(r"\b(?:File\.(?:open|write)|FileUtils\.mkdir_p|Dir\.mkdir)\b")


def _jekyll_config_excludes(text: str) -> Optional[list]:
    """_config.yml `exclude:` girdileri (blok ya da tek satirlik liste); yoksa []; taninmayan bicimde None."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^exclude[ \t]*:[ \t]*(.*?)[ \t]*(?:#.*)?$", line)
        if not m:
            continue
        rest = m.group(1)
        if rest.startswith("[") and rest.endswith("]"):
            items = [x.strip().strip("'\"") for x in rest[1:-1].split(",") if x.strip()]
        elif rest == "":
            items = []
            for nxt in lines[i + 1:]:
                if not nxt.strip() or nxt.lstrip().startswith("#"):
                    continue
                lm = re.match(r"^[ \t]*-[ \t]+(.*?)[ \t]*(?:#.*)?$", nxt)
                if not lm:
                    break
                items.append(lm.group(1).strip("'\""))
        else:
            return None
        return items if all(_JEKYLL_EXCLUDE_ITEM.match(x) for x in items) else None
    return []


def _jekyll_root_flag(repo_dir: Path) -> str:
    """Fix #891: `baseurl: /blog` yayin adresine aittir; yerelde kok adres "'/' not found" verir (ItsPatrq/minimal-categorized)."""
    config = repo_dir / "_config.yml"
    set_path = config.is_file() and re.search(r"^baseurl\s*:\s*['\"]?/?[\w.-]", read_text_any(config), re.M)
    return " --baseurl=" if set_path else ""


def _jekyll_generated_dirs(repo_dir: Path) -> Optional[tuple]:
    """(konteyner hazirlik komutu, not) ya da None."""
    cfg, ignore, plugins = repo_dir / "_config.yml", repo_dir / ".gitignore", repo_dir / "_plugins"
    if not (cfg.is_file() and ignore.is_file() and plugins.is_dir()):
        return None
    existing = _jekyll_config_excludes(read_text_any(cfg))
    if existing is None:
        return None
    ignored = []
    for raw_line in read_text_any(ignore).splitlines():
        m = re.match(r"^/?([A-Za-z0-9_][A-Za-z0-9_.-]*)/$", raw_line.strip())
        if m and m.group(1) not in _JEKYLL_KNOWN_OUT and not m.group(1).startswith("."):
            ignored.append(m.group(1))
    plugin_texts = []
    for rb in sorted(plugins.glob("*.rb"))[:60]:
        try:
            plugin_texts.append(read_text_any(rb))
        except OSError:
            continue
    dirs = [d for d in dict.fromkeys(ignored)
            if any(re.search(rf"""['"]{re.escape(d)}['"]""", t) and _RUBY_WRITE.search(t) for t in plugin_texts)]
    if not dirs:
        return None
    merged = list(dict.fromkeys(existing + dirs))
    cmd = f"printf 'exclude: [{', '.join(merged)}]\\n' > {JEKYLL_EXCLUDE_FILE}"
    note = (f"Fix #265: eklentinin yüklenirken yazdığı .gitignore'lu dizin(ler) ({', '.join(dirs)}) Jekyll okumasından "
            f"konteynerdeki ek yapılandırmayla dışlandı; depo dosyaları değişmedi")
    return cmd, note


def _ruby_docker_prelude(packages: list, webrick: bool) -> str:
    """Yalniz Docker yolu: bundle install'dan once calisan kabuk parcasi. Parcada cift tirnak ve dolar isareti yok
    (_containerize betigi sh -c "..." icine koyar). `||` yalniz kendi grubunu kapsar; apt/gem hatasi uyari yazar,
    kurulum surer."""
    parts = []
    if packages:
        parts.append("(apt-get update && apt-get install -y --no-install-recommends " + " ".join(packages)
                     + " || echo 'UYARI: apt ile sistem kutuphaneleri kurulamadi, kuruluma devam ediliyor')")
    if "nodejs" in packages:  # Fix #446: eski Debian'da paket depodan kalkmis olabilir (bullseye nodejs 404, metaflop-www)
        parts.append(f"(command -v node > /dev/null || ({container_node.install(20)}) || echo 'UYARI: Node kurulamadi')")
    if webrick:
        parts.append(f"(gem install webrick -v {WEBRICK_VERSION} --no-document --install-dir {WEBRICK_DIR}"
                     " || echo 'UYARI: webrick kurulamadi, kuruluma devam ediliyor')")
        parts.append(f"export RUBYLIB={WEBRICK_DIR}/gems/webrick-{WEBRICK_VERSION}/lib")
    return "; ".join(parts)


# Fix #151: go.mod'lu Hugo siteleri/temalari (Hugo modulleri) Go uygulamasi sanilip `go run .` aliyordu
# ("no Go files in /app"). Hugo karari tek yerde (_hugo_plan) verilir; _plan iki yerden cagirir.
_HUGO_CFG_EXTS = (".toml", ".yaml", ".yml", ".json")
_HUGO_THEME_COMPANIONS = {"languagecode", "defaultcontentlanguage", "params", "menu", "menus", "languages",
                          "markup", "taxonomies", "outputs", "permalinks"}
_HUGO_MODULE_KEYS = {"imports", "hugoversion", "mounts", "replacements"}
_HUGO_THEMES_DIR = "/tmp/themes"
_HUGO_YAML_KEY = re.compile(r"^([A-Za-z_][\w-]*)[ \t]*:", re.MULTILINE)
_HUGO_YAML_MODULE = re.compile(r"^module[ \t]*:[ \t]*\n((?:[ \t]+.*\n|[ \t]*\n)*)", re.MULTILINE | re.IGNORECASE)
_HUGO_YAML_MODULE_KEY = re.compile(r"^[ \t]+(imports|hugoversion|mounts|replacements)[ \t]*:", re.MULTILINE | re.IGNORECASE)


def _hugo_cfg_keys(path: Path) -> tuple:
    """(ust duzey anahtarlar [kucuk harf], [module] tablosu Hugo modulu mu). Yalniz ust duzey anahtarlara bakilir:
    girintili/tablo ici `theme`/`module` genel bir Go yapilandirmasinda da gecebilir."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")[:200_000]
    except OSError:
        return set(), False
    suffix = path.suffix.lower()
    if suffix in (".toml", ".json"):
        try:
            if suffix == ".toml":
                import tomllib
                data = tomllib.loads(text)
            else:
                data = json.loads(text)
        except ValueError:  # TOMLDecodeError ve JSONDecodeError ValueError alt sinifidir
            return set(), False
        if not isinstance(data, dict):
            return set(), False
        low = {str(k).lower(): v for k, v in data.items()}
        module = low.get("module")
        module_ok = isinstance(module, dict) and any(str(k).lower() in _HUGO_MODULE_KEYS for k in module)
        return set(low), module_ok
    keys = {m.group(1).lower() for m in _HUGO_YAML_KEY.finditer(text)}
    block = _HUGO_YAML_MODULE.search(text + "\n")
    return keys, bool(block and _HUGO_YAML_MODULE_KEY.search(block.group(1)))


def _hugo_cfg_is_strong(path: Path) -> bool:
    """Kok config.* dosyasi Hugo'ya ozgu anahtar tasiyor mu: baseURL, [module] (imports/hugoVersion/...) ya da
    `theme` + baska bir Hugo anahtari. Yalniz `theme`/`module` kelimesi ya da genel config.yaml yetmez."""
    keys, module_ok = _hugo_cfg_keys(path)
    return "baseurl" in keys or module_ok or ("theme" in keys and bool(keys & _HUGO_THEME_COMPANIONS))


def _hugo_config_files(base: Path) -> list:
    """base altindaki Hugo yapilandirma dosyalari: kok hugo.*, config.* ve config/_default/{hugo,config}.*."""
    files = []
    for stem in ("hugo", "config"):
        files += [base / f"{stem}{e}" for e in _HUGO_CFG_EXTS]
    files += [base / "config" / "_default" / f"{stem}{e}" for stem in ("hugo", "config") for e in _HUGO_CFG_EXTS]
    return [f for f in files if f.is_file()]


def _hugo_site_config(base: Path) -> bool:
    """Kokte guclu bir Hugo SITE yapilandirmasi var mi (theme.toml tek basina sayilmaz)."""
    for f in _hugo_config_files(base):
        if f.parent.name == "_default" or f.stem == "hugo":
            return True  # hugo.* ve config/_default/{hugo,config}.* Hugo'ya ozgudur
        if _hugo_cfg_is_strong(f):  # kok config.*: anahtarlara bakilir
            return True
    return False


def _hugo_theme_values(path: Path) -> list:
    """Yapilandirmadaki ust duzey `theme` degeri (dize ya da liste) -> dize listesi."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")[:200_000]
    except OSError:
        return []
    suffix = path.suffix.lower()
    if suffix in (".toml", ".json"):
        try:
            if suffix == ".toml":
                import tomllib
                data = tomllib.loads(text)
            else:
                data = json.loads(text)
        except ValueError:
            return []
        val = next((v for k, v in data.items() if str(k).lower() == "theme"), None) if isinstance(data, dict) else None
        if isinstance(val, str):
            return [val]
        return [x for x in val if isinstance(x, str)] if isinstance(val, list) else []
    m = re.search(r"^theme[ \t]*:[ \t]*(.*)$", text, re.MULTILINE | re.IGNORECASE)
    if not m:
        return []

    def _clean(s: str) -> str:
        return re.sub(r"\s+#.*$", "", s).strip().strip("'\"").strip()

    inline = re.sub(r"\s+#.*$", "", m.group(1)).strip()
    if inline.startswith("["):
        return [_clean(x) for x in inline.strip("[]").split(",") if _clean(x)]
    if inline:
        return [_clean(inline)]
    items = []
    for line in text[m.end():].splitlines():
        lm = re.match(r"^[ \t]*-[ \t]*(.+)$", line)
        if not lm:
            if line.strip() and not line.lstrip().startswith("#"):
                break
            continue
        items.append(_clean(lm.group(1)))
    return items


def _safe_hugo_theme_name(name: str) -> bool:
    """Ad kabuk komutuna girer: yalniz harf, rakam ve `_ . -`; `.`/`..`/yalniz noktalar ve `-` ile baslayanlar reddedilir."""
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]+", name)) and not name.startswith("-") and name.strip(".") != ""


def _hugo_theme_name(repo_dir: Path, example: Path) -> Optional[str]:
    """exampleSite yapilandirmasindaki `theme` adi; guvenli adlar arasindan repo/module adiyla eslesen, yoksa ilki."""
    names = [n for f in _hugo_config_files(example) for n in _hugo_theme_values(f)]
    safe = [n for n in names if _safe_hugo_theme_name(n)]
    if not safe:
        return None
    hints = {repo_dir.name.lower(), _go_module_short_name(repo_dir)}
    return next((n for n in safe if n.lower() in hints), safe[0])


_HUGO_THEMES_SETTING = re.compile(r"""^\s*["']?themesDir["']?\s*[:=]\s*["']?([^"'\s,#]+)""", re.MULTILINE | re.IGNORECASE)


def _hugo_configured_theme_link(example: Path, name: str) -> str:
    """Fix #593 (jetsung/hugo-side): yapilandirmadaki goreli `themesDir` komuttaki --themesDir'i ezer ve depo klasorunun
    ustunu gosterir (`../..`); konteynerde orasi `/`dir ve tema yoktur. Tema oraya da baglanir; depo icini gosteriyorsa gerekmez."""
    for config in _hugo_config_files(example):
        try:
            found = _HUGO_THEMES_SETTING.search(config.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
        if found and found.group(1).startswith(".."):
            target = posixpath.normpath(posixpath.join("/app/exampleSite", found.group(1)))
            if target == "/":
                return f" && ([ -e /{name} ] || ln -s /app /{name})"
    return ""


def _hugo_example_plan(repo_dir: Path, port: int, name: Optional[str], note: str, theme_flag: str = "") -> dict:
    """Temanin kendi `exampleSite` sitesi; depo, konteynerde `name` adli tema klasoru olarak baglanir."""
    run = (f"hugo server --source exampleSite --bind 0.0.0.0 --port {port} "
           f"--baseURL http://localhost:{port}/ --appendPort=false")
    plan = dict(framework="hugo", tool="hugo", image=_hugo_image(repo_dir), install=None, run=run,
                note=" | ".join(n for n in (note, _hugo_version_note(repo_dir)) if n))
    if name:
        # Yalniz konteyner: /tmp/themes yerel komuta sizmaz (docker_only -> analyze_polyglot yerel yolu atlar)
        plan.update(run=f"{run} --themesDir {_HUGO_THEMES_DIR}{theme_flag}", docker_only=True,
                    docker_pre=f"mkdir -p {_HUGO_THEMES_DIR} && ln -sfn /app {_HUGO_THEMES_DIR}/{name}"
                               f"{_hugo_configured_theme_link(repo_dir / 'exampleSite', name)}")
    return plan


def _hugo_theme_without_gomod(repo_dir: Path, port: int) -> Optional[dict]:
    """Fix #544: go.mod tasimayan Hugo temasi (theme.toml + layouts/). exampleSite varsa o calisir: jetsung/hugo-side
    `hugo serve --source=exampleSite`; hugotex-dev/HugoTeX yapilandirmasinda `theme` yok, README `-t ../..` veriyor,
    bu yuzden tema adi komutla verilir. exampleSite yoksa kutuphane (Fix #151 ile ayni karar)."""
    if not ((repo_dir / "theme.toml").is_file() and (repo_dir / "layouts").is_dir()):
        return None
    example = repo_dir / "exampleSite"
    if not (example.is_dir() and _hugo_config_files(example)):
        return dict(framework="library", tool="hugo", image="", install=None, run=None,
                    library_reason="Fix #544: Hugo teması; çalıştırılabilir site ve exampleSite yok (kütüphane)")
    declared = _hugo_theme_name(repo_dir, example)
    fallback = re.sub(r"[^a-z0-9-]", "", repo_dir.name.lower()) or "theme"
    return _hugo_example_plan(repo_dir, port, declared or fallback, "Fix #544: Hugo teması; exampleSite çalıştırılıyor",
                              "" if declared else f" --theme {fallback}")


def _hugo_plan(repo_dir: Path, port: int, with_gomod: bool = False) -> Optional[dict]:
    """Hugo plani (Fix #151: tek yardimci). `with_gomod=False` eski go.mod'suz kosul ve komutu AYNEN uretir.

    `with_gomod=True` (go.mod dalinin basindan): yalniz (a) ornek/test klasorleri disinda `package main` yoksa VE
    (b) guclu bir Hugo isareti varsa Hugo secilir; yoksa None (Go yolu eskisi gibi surer). Kokte calistirilabilir
    site (content/ + site yapilandirmasi; Hugo modulleriyle kurulan siteler dahil) -> kok; yoksa exampleSite ->
    `--source exampleSite`; ikisi de yoksa komut uydurulmaz: framework="library" isaretli plan (analyze_polyglot).
    """
    def has(name: str) -> bool:
        return (repo_dir / name).exists()

    run = f"hugo server --bind 0.0.0.0 --port {port} --baseURL http://localhost:{port}/ --appendPort=false"
    if not with_gomod:
        hugo_cfg = any(has(f) for f in ("hugo.toml", "hugo.yaml", "hugo.json", "config.toml", "config.yaml", "config.json"))
        if not (hugo_cfg and (repo_dir / "content").is_dir() and (has("layouts") or has("themes"))):
            return _hugo_theme_without_gomod(repo_dir, port)
        note = None
    else:
        site_cfg = _hugo_site_config(repo_dir)
        if not (site_cfg or has("theme.toml")):  # ucuz kontrol once: guclu Hugo isareti yok
            return None
        if _go_app_scan(repo_dir)[1]:  # gercek Go uygulamasi (package main) -> Go yolu degismez
            return None
        if not (site_cfg and (repo_dir / "content").is_dir()):
            example = repo_dir / "exampleSite"
            if not example.is_dir():
                return dict(framework="library", tool="hugo", image="", install=None, run=None,
                            library_reason="Fix #151: Hugo teması/modülü (go.mod var) ama kökte çalıştırılabilir site "
                                           "ve exampleSite yok → çalıştırma komutu uydurulmadı (kütüphane)")
            return _hugo_example_plan(repo_dir, port, _hugo_theme_name(repo_dir, example),
                                      "Fix #151: kökte site yok, exampleSite çalıştırılıyor")
        note = "Fix #151: go.mod var ama `package main` yok ve Hugo sitesi → Hugo"
    if has("package.json"):
        # Fix #144: PostCSS/Tailwind gibi Hugo Pipes araclari node_modules ister (felipecordero.github.io:
        # "Cannot find module 'tailwindcss'"). hugomods exts imaji node/npm icerir.
        npm = "npm ci" if has("package-lock.json") else "npm install"
        run = f"{npm} --no-audit --no-fund && {run}"
    plan = dict(framework="hugo", tool="hugo", image=_hugo_image(repo_dir), install=None, run=run)
    notes = [n for n in (note, _hugo_version_note(repo_dir)) if n]
    if notes:
        plan["note"] = " | ".join(notes)
    return plan


_LOOSE_GO_NOTE = "Fix #545: kökte main.go var, go.mod yok → `go mod init` ile üretilecek"


def _loose_go_program(repo_dir: Path) -> bool:
    """Fix #545: kokte `package main` olan main.go, go.mod'suz ve baska ekosistem isareti yok (MrDevAnony/MyIP;
    README: `go mod init MyIP && go mod tidy && go build`)."""
    main = repo_dir / "main.go"
    others = ("go.mod", "pom.xml", "build.gradle", "Gemfile", "composer.json", "package.json", "deno.json")
    if not main.is_file() or any((repo_dir / name).exists() for name in (*others, *PRE_MODULE_GO_MARKERS)):
        return False
    return bool(re.search(r"^package\s+main\b", read_text_any(main), re.M))


def _go_readme_plan(repo_dir: Path, port: int) -> tuple:
    """(arguman, not). Fix #693: adi ornekte gecen ikili bu modulun BASKA bir main paketiyse (cmd/apispec) onun ornegi secilen
    hedefe (cmd/apidiag) verilmez; hedefin kendi adiyla yazilan ornek aranir."""
    from backend.services.readme_args import binary_names, readme_cli_plan, without_sample_paths
    names = binary_names(repo_dir)
    target = _go_main_target(repo_dir).rsplit("/", 1)[-1]
    others = {rel.rsplit("/", 1)[-1] for rel in _go_scan_packages(repo_dir).pkgs} - {target, "."}
    if target == "." or not others.intersection(names):
        return readme_cli_plan(repo_dir, names, port)
    args, note = readme_cli_plan(repo_dir, [target, *(n for n in names if n not in others and n != target)], port)
    return without_sample_paths(args, repo_dir), note


def _plan(repo_dir: Path, port: int) -> Optional[dict]:
    """(framework, tool, image, install, run) for the first ecosystem marker found at repo root."""
    def has(name: str) -> bool:
        return (repo_dir / name).exists()

    def read(name: str) -> str:
        p = repo_dir / name
        return p.read_text(encoding="utf-8", errors="ignore").lower() if p.exists() else ""

    def _health(extra: str) -> dict:  # Fix #66: README curl ornegindeki port (komutta port bayragi yoksa)
        from backend.services.readme_args import readme_plan_health_port
        hp, note = readme_plan_health_port(repo_dir, extra)
        return dict(health_port=hp, health_note=note) if hp else {}

    if has("Cargo.toml"):
        from backend.services import dioxus_web
        if shutil.which("docker") and (dioxus := dioxus_web.plan(repo_dir, port)):  # Fix #528
            return dict(framework="rust", tool="cargo", image="rust:1", **dioxus)
        from backend.services.readme_args import readme_cli_plan, binary_names
        cargo_cmd = _cargo_run(repo_dir)
        # Fix #70: birden cok [[bin]] varsa yalniz secilen binary'nin README argumani alinir (orn. clippy-driver -> cargo-clippy degil)
        m_bin = re.search(r"--bin\s+(\S+)", cargo_cmd)
        target_bins = [m_bin.group(1)] if m_bin else binary_names(repo_dir)
        extra, readme_note = readme_cli_plan(repo_dir, target_bins, port)
        run = cargo_cmd + (f" -- {extra}" if extra else "")
        # Fix #314: `cargo run -p X` ozellik birlesimi `cargo build` (tum calisma alani) ile ayri oldugundan bagimliliklari ikinci
        # kez derler (rim-server: 10 dk derleme, sonra ~270 kutu yeniden; sunucu limitten once baslamadi). Ayni -p/--bin ile derle.
        m_pkg = re.search(r"\s-p\s+(\S+)", cargo_cmd)
        build = "cargo build" + (f" -p {m_pkg.group(1)}" + (f" --bin {m_bin.group(1)}" if m_bin else "") if m_pkg else "")
        return dict(framework="rust", tool="cargo", image="rust:1", install=build, run=run,
                    readme_note=readme_note, **_health(extra))
    if has("go.mod"):
        hugo = _hugo_plan(repo_dir, port, with_gomod=True)  # Fix #151: Hugo siteleri/temalari go.mod tasiyabilir
        if hugo:
            return hugo
        extra, readme_note = _go_readme_plan(repo_dir, port)
        from backend.services.go_sum import go_sum_incomplete
        from backend.services.go_embed import go_embed_plan
        notes = []
        install = "go mod download"
        if go_sum_incomplete(repo_dir):  # Fix #156: go.sum yok/eksik (orn. .gitignore'da) -> download yetmez, tidy yazar
            install = "go mod tidy"
            notes.append("Fix #156: go.sum eksik → `go mod tidy` ile tamamlanacak")
        embed = go_embed_plan(repo_dir)  # Fix #157: eslesmeyen //go:embed hedefi (docker_pre/docker_only/note)
        if embed.get("note"):
            notes.append(embed["note"])
        plan = dict(framework="go", tool="go", image=_go_runtime_image(repo_dir), install=install,
                    run=f"{_go_run_prefix(repo_dir, '')} {_go_main_target(repo_dir)}" + (f" {extra}" if extra else ""),
                    readme_note=readme_note, **_health(extra))
        if embed:
            plan.update(docker_pre=embed["docker_pre"], docker_only=True)
        if "health_port" not in plan:  # Fix #231: README'de port yoksa hedef paketteki tek sabit dinleme literali
            literal = _go_target_listen_port(repo_dir, _go_main_target(repo_dir))
            if literal:
                plan["health_port"] = literal
                notes.append(f"Fix #231: hedef pakette sabit dinleme portu :{literal}; eşleme ve sağlık kontrolü bu porta")
        if notes:
            plan["note"] = " | ".join(notes)
        return plan
    loose_go = _loose_go_program(repo_dir)
    if loose_go or any(has(m) for m in PRE_MODULE_GO_MARKERS):
        from backend.services.readme_args import readme_cli_plan, binary_names
        extra, readme_note = readme_cli_plan(repo_dir, binary_names(repo_dir), port)
        # dep'in vendor/'i modules.txt icermez; go.mod uretilince Go vendor modunu secip tutarsizlik hatasi verir -> -mod=mod
        vendor_flag = " -mod=mod" if (repo_dir / "vendor").is_dir() and not (repo_dir / "vendor" / "modules.txt").exists() else ""
        mod = infer_go_module_path(repo_dir)
        return dict(framework="go", tool="go", image="golang:1",
                    install=f"go mod init {mod} && go mod tidy",
                    run=f"{_go_run_prefix(repo_dir, vendor_flag)} {_go_main_target(repo_dir)}" + (f" {extra}" if extra else ""),
                    note=_LOOSE_GO_NOTE if loose_go else "Go modül öncesi (dep) → go.mod üretilecek", readme_note=readme_note, **_health(extra))
    if has("pom.xml"):
        mvn = "./mvnw" if has("mvnw") else "mvn"
        module = maven_modules.select_module(repo_dir)
        if module:  # Fix #421: toplayici kok pom; yalniz secilen modul ve bagimliliklari derlenir
            profile = maven_modules.local_profile(repo_dir / module)
            extras = maven_build.prepare(repo_dir, _java_node_extras(repo_dir))
            note = maven_modules.module_note(module, profile)
            sample_env, env_source = module_env.module_env(repo_dir, module)  # Fix #425
            if sample_env:
                note += f" | Fix #425: `{module}` modülünün zorunlu ayarları deponun {env_source} örneğinden verildi"
            # `install` yalniz konteynerin gecici ~/.m2'sine yazsin: Docker varken yerel mvn kullanilmaz
            return dict(framework="java_maven", tool="mvn", image=_java_image(repo_dir, "maven"),
                        install=f"{mvn} {maven_build.BUILD_FLAGS} -pl {module} -am {maven_build.flatten_goal(repo_dir)}install",
                        run=f"{mvn} -q -pl {module} {maven_modules.run_goal(repo_dir)} -Dspring-boot.run.arguments=--server.port={port}"
                            + (f" -Dspring-boot.run.profiles={profile}" if profile else ""),
                        docker_only=bool(shutil.which("docker")), extra_env=sample_env, **_spring_headless_extras(repo_dir / module),
                        **{**extras, "note": " | ".join(x for x in (note, extras.get("note")) if x)})
        spring = "spring-boot" in read("pom.xml")
        run = f"{mvn} -q spring-boot:run -Dspring-boot.run.arguments=--server.port={port}" if spring \
            else f"{mvn} -q exec:java"
        return dict(framework="java_maven", tool="mvn", image=_java_image(repo_dir, "maven"),
                    install=f"{mvn} {maven_build.BUILD_FLAGS} package", run=run, **(_spring_headless_extras(repo_dir) if spring else {}),
                    **maven_build.prepare(repo_dir, _java_node_extras(repo_dir)))
    if has("build.gradle") or has("build.gradle.kts"):
        if "com.android" in read("build.gradle") + read("build.gradle.kts") or has("app/src/main/AndroidManifest.xml"):
            return None  # Android app/library: needs an emulator, nothing to serve
        gradle = "./gradlew" if has("gradlew") else "gradle"
        run = f"{gradle} bootRun --args=--server.port={port}" if "springframework.boot" in read("build.gradle") + read("build.gradle.kts") \
            else f"{gradle} run"
        module = gradle_modules.boot_module(repo_dir) or ""  # Fix #808: uygulama alt projede
        if module:
            run = f"{gradle} {module}:bootRun --args=--server.port={port}"
        return dict(framework="java_gradle", tool="gradle" if gradle == "gradle" else "java",
                    image=_java_image(repo_dir, "gradle" if gradle == "gradle" else "gradlew"),
                    # Fix #802: `build` kapsam/stil denetimlerini de kosar; testsiz kosuda kover %0 der ve dusurur (hononeko/miru
                    # 04feaa6). `assemble` degil: arayuz derlemesini `build`e baglayan projeler var.
                    install=f"{gradle} {module + ':' if module else ''}build -x test -x check", run=run, **_java_node_extras(repo_dir))
    if has("Gemfile"):
        gemfile = read("Gemfile")
        if _has_gem(gemfile, "jekyll", "github-pages") or _jekyll_theme(repo_dir, gemfile):
            # Fix #149: Jekyll < 4.3 + Ruby 3 webrick'siz kalir. `bundle add` kullanicinin Gemfile'ini degistirirdi;
            # bunun yerine webrick konteynerde /opt altina kurulur, RUBYLIB ile verilir (yalniz Docker yolu: docker_pre)
            image = _ruby_image(repo_dir)
            run = f"bundle exec jekyll serve --host 0.0.0.0 --port {port}{_jekyll_root_flag(repo_dir)}"
            docker_pre = _ruby_docker_prelude(_ruby_apt_packages(repo_dir, gemfile),
                                              _jekyll_needs_webrick(repo_dir, gemfile, image))
            extra: dict = {}
            generated = _jekyll_generated_dirs(repo_dir)  # Fix #265
            if generated:
                docker_pre = f"{docker_pre}; {generated[0]}" if docker_pre else generated[0]
                extra = dict(docker_run=f"{run} --config _config.yml,{JEKYLL_EXCLUDE_FILE}", note=generated[1])
            return dict(framework="jekyll", tool="bundle", image=image, install="bundle install", run=run,
                        docker_pre=docker_pre, **extra)
        rails = _has_gem(gemfile, "rails") or (repo_dir / "bin" / "rails").exists()
        run = f"bundle exec rails server -b 0.0.0.0 -p {port}" if rails else _rack_run(repo_dir, gemfile, port)
        if rails and _rails_sqlite_prepare(repo_dir):  # Fix #130
            run = f"bundle exec rails db:prepare && {run}"
        elif rails and _rails_server_db_prepare(repo_dir):  # Fix #238
            run = f"{RAILS_SERVER_DB_PREPARE} && {run}"
        elif rails and (tpl := _rails_database_template(repo_dir)) and _rails_sqlite_prepare(repo_dir, repo_dir / "config" / tpl):
            # Fix #270: yalniz konteyner icinde kopyalanir (gitignored hedef); mevcut database.yml'e dokunulmaz
            run = f"([ -f config/database.yml ] || cp config/{tpl} config/database.yml) && {RAILS_SERVER_DB_PREPARE} && {run}"
        elif rails and _rails_engine_dummy_prepare(repo_dir):  # Fix #270, Fix #289 (motorda db:prepare yok -> db:migrate)
            run = f"{RAILS_ENGINE_DB_MIGRATE} && {run}"
        if not rails:
            from backend.services import ruby_db_setup
            run = ruby_db_setup.with_setup(repo_dir, run)  # Fix #494
            from backend.services import rack_db_sidecar  # Fix #447
            run = rack_db_sidecar.prepare_command(repo_dir) + run
        apt = _ruby_apt_packages(repo_dir, gemfile)
        js_build = _rails_js_build_cmd(repo_dir, gemfile) if rails else None
        if js_build:  # Fix #219
            run = f"{js_build} && {run}"
        image = _ruby_image(repo_dir)
        return dict(framework="ruby_rails" if rails else "ruby_rack", tool="bundle", image=image,
                    install=_bundle_install(repo_dir, image), run=run,
                    docker_pre=_ruby_docker_prelude(apt, False))  # Fix #149
    sinatra_rb = next((f.name for f in sorted(repo_dir.glob("*.rb"))
                       if re.search(r"require\s+['\"]sinatra", f.read_text(encoding="utf-8", errors="ignore"))), None)
    if sinatra_rb or has("config.ru"):
        # Gemfile-less Ruby: install the web stack ad hoc
        # Ruby>=1.9 dropped "." from $LOAD_PATH, hence -I .
        run = (f"ruby -I . {sinatra_rb} -o 0.0.0.0 -p {port}" if sinatra_rb else f"rackup -o 0.0.0.0 -p {port}")
        return dict(framework="ruby_rack", tool="ruby", image="ruby:3",
                    install="gem install sinatra puma rackup", run=run)
    hugo = _hugo_plan(repo_dir, port)  # go.mod'suz Hugo: kosul ve komut eskisiyle ayni (Fix #118/#143/#144 korunur)
    if hugo:
        return hugo
    if has("composer.json") or has("index.php"):
        if has("artisan"):
            run = " && ".join([*_laravel_prepare(repo_dir), f"php artisan serve --host=0.0.0.0 --port={port}"])  # Fix #239
        else:
            docroot = "public" if (repo_dir / "public").is_dir() else "."
            run = php_package.workbench_run(repo_dir, port) or f"php -S 0.0.0.0:{port} -t {docroot}"  # Fix #548
        # Fix #147: Windows baglama noktasina arsiv acmak yavas; serveroshq/panel'de laravel/framework'un unzip'i
        # Composer'in 300 sn surec sinirini asti. Sinir 1800 sn'ye cikarilir.
        install = "COMPOSER_PROCESS_TIMEOUT=1800 composer install --no-interaction" if has("composer.json") else None
        exts = _php_missing_exts(repo_dir) if install else []
        if exts:  # Fix #146
            image = _php_image(repo_dir)
            install = (f"{PHP_GIT_PRELUDE} && "  # Fix #210
                       f"curl -sSLf -o /usr/local/bin/install-php-extensions {PHP_EXT_INSTALLER} && "
                       f"chmod +x /usr/local/bin/install-php-extensions && "
                       f"install-php-extensions {' '.join(exts)} @composer && {install}")
            return dict(framework="php", tool="php", image=image, install=install, run=run,
                        volumes=_php_vendor_volumes(repo_dir))  # Fix #150
        return dict(framework="php", tool="php", image="composer:2", install=install, run=run,
                    volumes=_php_vendor_volumes(repo_dir))  # Fix #150
    deno_entry = None
    if not has("package.json"):
        deno_entry = next((f.name for f in sorted(repo_dir.glob("*.ts"))
                           if re.search(r"deno\.land/|jsr:|\bDeno\.", f.read_text(encoding="utf-8", errors="ignore"))), None)
    if deno_entry and not (has("deno.json") or has("deno.jsonc")):
        return dict(framework="deno", tool="deno", image="denoland/deno:latest", install=None,
                    run=f"deno run -A {deno_entry}")
    if has("deno.json") or has("deno.jsonc"):
        tasks = read("deno.json") + read("deno.jsonc")
        run = "deno task start" if '"start"' in tasks else ("deno task dev" if '"dev"' in tasks else "deno run -A main.ts")
        return dict(framework="deno", tool="deno", image="denoland/deno:latest", install=None, run=run)
    return None


# Fix #145: calistirmak icin hata ayiklama bilgisi ve artimli derleme onbellegi gerekmez; ikisi target/'in buyuk
# kismidir (sora-to-ki: tek derleme 4,7 GB). Yalniz Docker yolunda: kurulum ve calistirma ayni betikte, ayni
# ortamla calisir. Yerel yolda kurulum ayri surecte oldugundan farkli profil ortami her seyi yeniden derletir.
RUST_LEAN_ENV = ("CARGO_PROFILE_DEV_DEBUG=0", "CARGO_INCREMENTAL=0")

# Fix #186: buyuk bagimlilik agaci konteynerde cok sayida rustc'yi ayni anda calistirinca Docker Desktop bellek sinirini
# asar: "failed to write ... rmeta/rlib: Cannot allocate memory (os error 12)" (Authkestra 4 kayit, rim-server,
# rari, fluidbox; hepsi rust_docker). Cargo.lock'ta bu kadar ya da daha cok paket varsa paralel is sayisi sinirlanir;
# kucuk projelerin komutu degismez. Yalniz Docker yolu (yerel yolda kurulum ayri surectedir).
RUST_LOW_MEM_JOBS_ENV = "CARGO_BUILD_JOBS=2"
RUST_LOW_MEM_MIN_PACKAGES = 300


def _rust_low_mem_env(repo_dir: Path) -> tuple:
    lock = repo_dir / "Cargo.lock"
    if not lock.is_file():
        return ()
    text = lock.read_text(encoding="utf-8", errors="ignore")
    if len(re.findall(r"^\[\[package\]\]", text, re.MULTILINE)) >= RUST_LOW_MEM_MIN_PACKAGES:
        return (RUST_LOW_MEM_JOBS_ENV,)
    return ()


# Fix #232: clap `#[arg(env = "X_HOST", default_value = "127.0.0.1")]` sunucuyu yalniz konteyner loopback'ine baglar; env
# adi kaynaktan okunur (aiwatchdogs.in: hub/src/main.rs:30 AIWATCHDOGS_HOST). Kesin tek bir bind env varsa 0.0.0.0
# verilir ve ana makinede port yalniz 127.0.0.1'e yayimlanir. Kimlik dogrulama dokunulmaz: kaynakta loopback kontrolu +
# token sarti (dinotty: is_loopback() ve DINOTTY_TOKEN) gorulurse kural uygulanmaz (insan girdisi).
_RUST_BIND_ENV = re.compile(
    r'env\s*=\s*"([A-Z][A-Z0-9_]{2,40})"[^\n\]]{0,120}?default_value\s*=\s*"(?:127\.0\.0\.1|localhost)"'
    r'|default_value\s*=\s*"(?:127\.0\.0\.1|localhost)"[^\n\]]{0,120}?env\s*=\s*"([A-Z][A-Z0-9_]{2,40})"'
)
_RUST_BIND_NAME = re.compile(r"(?:^|_)(?:HOST|BIND|ADDR|ADDRESS|LISTEN)(?:$|_)")
_RUST_BIND_NOT = re.compile(r"(?:^|_)(?:DB|DATABASE|REDIS|SMTP|MAIL|PG|POSTGRES|MYSQL|UPSTREAM|PROXY)(?:$|_)")
_RUST_TOKEN_GATE = re.compile(r"is_loopback\s*\(")
# Fix #293: clap yerine `std::env::var("X_BIND")` okuyup yakininda loopback varsayilanina dusen kod (dinotty resolve_bind)
_RUST_ENV_VAR = re.compile(r'\benv::var(?:_os)?\(\s*"([A-Z][A-Z0-9_]{2,40})"\s*\)')
_RUST_LOOPBACK_DEFAULT = re.compile(r'LOCALHOST|"127\.0\.0\.1"|"localhost"|Ipv4Addr::new\(\s*127\s*,')


def _rust_bind_env(repo_dir: Path) -> Optional[str]:
    """Kaynakta tek bir `env = "X_HOST", default_value = "127.0.0.1"` varsa env adi; yoksa/belirsizse/token sartliysa None."""
    names: set[str] = set()
    for f in iter_repo_files(repo_dir, (".rs",), max_files=400, skip_dirs=SKIP_DIRS | {"target"}):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:200_000]
        except OSError:
            continue
        found = {m.group(1) or m.group(2) for m in _RUST_BIND_ENV.finditer(text)}
        found |= {m.group(1) for m in _RUST_ENV_VAR.finditer(text)  # Fix #293
                  if _RUST_LOOPBACK_DEFAULT.search(text[max(0, m.start() - 500):m.end() + 500])}
        found = {n for n in found if _RUST_BIND_NAME.search(n) and not _RUST_BIND_NOT.search(n)}
        if not found:
            continue
        # bind env'in bulundugu dosyada loopback degilse token isteyen bir kontrol varsa 0.0.0.0 verilmez (insan girdisi)
        if any(re.search(r"token", text[max(0, g.start() - 600):g.end() + 600], re.IGNORECASE)
               for g in _RUST_TOKEN_GATE.finditer(text)):
            return None
        names |= found
    return next(iter(names)) if len(names) == 1 else None


def _containerize(repo_dir: Path, port: int, image: str, install: Optional[str], run: str,
                  extra_env: tuple = (), app_port: Optional[int] = None, pre: str = "",
                  volumes: tuple = (), loopback_publish: bool = False) -> str:
    # Commands that pass the port explicitly listen on it; otherwise guess the app's hardcoded port
    if app_port is None:
        app_port = port if str(port) in run else (infer_app_port(repo_dir) or port)
    script = f"{install} && {run}" if install else run
    if pre:  # Fix #149: apt/webrick hazirligi bundle install'dan once; `;` ile ayrilir, hatasi kurulumu durdurmaz
        script = f"{pre}; {script}"
    # The script is wrapped in sh -c "..."; nested double quotes (go -ldflags "...") would break it.
    # go_ldflags values only contain whitelisted characters, so single quotes are safe here.
    script = script.replace('"', "'")
    from backend.services import build_volumes
    modules, modules_env = build_volumes.node_modules(repo_dir, script)  # Fix #763, #764
    volumes, extra_env = (*volumes, *modules), (*extra_env, *modules_env)
    mount = repo_dir.resolve().as_posix()
    name = f"rr_{re.sub(r'[^a-z0-9]', '', repo_dir.name.lower())[:30]}_{port}"
    env = "".join(f"-e {e} " for e in extra_env)  # callers pass module constants only
    # Fix #150: anonim birimler (yalniz konteyner yolu; callers pass validated /app/... paths)
    anon = "".join(f" -v {v}" for v in volumes)
    # Fix #220: resmi Hugo imajinin ENTRYPOINT'i `hugo "$@"`; kabuk komutu icin sh'a cevrilir (hugomods'ta kabuk
    # zaten varsayilan). Imaj `hugo` kullanicisiyla calisir; hugomods ile ayni olsun diye root.
    shell = "--user root --entrypoint sh " if image.startswith(HUGO_GHCR_IMAGE + ":") else ""
    tail = f"{image} -c" if shell else f"{image} sh -c"
    publish = f"127.0.0.1:{port}:{app_port}" if loopback_publish else f"{port}:{app_port}"  # Fix #232
    return (f'docker run --rm --name {name} -p {publish} -e PORT={app_port} {env}'
            f'-v "{mount}:/app"{anon} -w /app {shell}{tail} "{script}"')


# Fix #820 (davefx/clipboardwire 6da2257): son asamada `useradd -M ... cw` + `USER cw`: kullanicinin ev dizini yok, Docker HOME=/
# verir; uygulama yapilandirma/gunluk dizinini `$HOME/.config` altinda acarken `Permission denied` ile coker (panic, cikis 101).
_ADD_USER = re.compile(r"\b(?:useradd|adduser)\b([^\n]*)", re.IGNORECASE)
_NO_HOME_FLAG = re.compile(r"(?:^|\s)(?:--no-create-home|-[a-zA-Z]*[MH][a-zA-Z]*)(?=\s|$)")


def runs_as_user_without_home(repo_dir: Path) -> bool:
    """Dockerfile'in son asamasi, ev dizinsiz (`useradd -M`, `adduser -H`) olusturulan kullaniciyla calisir."""
    try:
        text = (repo_dir / "Dockerfile").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    text = re.sub(r"\\[ \t]*\r?\n", " ", text)
    final = re.split(r"(?im)^\s*FROM\b", text)[-1]
    users = re.findall(r"(?im)^\s*USER\s+([^\s:]+)", final)
    user = users[-1] if users else ""
    if not user or user in ("root", "0"):
        return False
    for added in _ADD_USER.finditer(text):
        args = added.group(1)
        if _NO_HOME_FLAG.search(args) and re.search(rf"(?:^|[\s=]){re.escape(user)}(?=\s|$|[;&|])", args):
            return True
    return False


def _dockerfile_cmds(repo_dir: Path, port: int) -> tuple:
    app_port = infer_app_port(repo_dir) or port
    tag = "rr_" + re.sub(r"[^a-z0-9]", "", repo_dir.name.lower())[:30]
    home = " -e HOME=/tmp" if runs_as_user_without_home(repo_dir) else ""  # Fix #820
    return (f"docker build -t {tag} .",
            f"docker run --rm --name {tag}_{port} -p {port}:{app_port} -e PORT={app_port}{home} {tag}")


_FIX473_NOTE = "Fix #473: diskte Flask giriş dosyası yok; hayalet app.py yerine depodaki Dockerfile kullanıldı"


def dockerfile_stack(repo_dir: Path, port: int, markers: list, note: str = _FIX473_NOTE) -> Optional[StackInfo]:
    """Fix #473: yerel giris dosyasi bulunamayan uygulama icin deponun kendi Dockerfile'i.

    ChurtLabs/FlintTrade: Flask bagimliligi var, `Flask(__name__)` ya da argumansiz fabrika tek degil; hayalet
    `flask --app app.py` -> `Could not import 'app'`. Kokteki Dockerfile ise uygulamayi kendi betigiyle baslatiyor.
    Yalniz Dockerfile sunucu sinyali tasiyorsa ve Docker varsa; aksi halde None (eski davranis)."""
    if not dockerfile_serves(repo_dir) or not shutil.which("docker"):
        return None
    install, run = _dockerfile_cmds(repo_dir, port)
    service = {"id": "backend", "role": "backend", "name": "Service (dockerfile)", "framework": "dockerfile",
               "working_dir": ".", "install_command": install, "run_command": run, "port": port, "enabled": True}
    return StackInfo(
        framework="dockerfile", is_standard=True, install_command=install, run_command=run, has_dockerfile=True,
        detected_files=[*markers, note],
        services=[service])


UNIX_ONLY_CRATES = ("jemalloc-sys", "tikv-jemalloc-sys", "jemallocator", "nix ", "libsystemd", "rocksdb")
# Fix #175: yerel Windows derlemesinde sistem araci (NASM / Perl modulleri) isteyen kaynaktan derleyen crate'ler.
# aredl-backend-v2: aws-lc-sys "NASM command not found"; mCaptcha: openssl-src (vendored) `perl Configure` basarisiz.
# Yalniz Docker varken konteyner yoluna gecilir; Docker yoksa yerel yol eskisi gibi denenir.
WINDOWS_TOOL_CRATES = ("aws-lc-sys", "openssl-src")
# Fix #335: #175 her aws-lc-sys'i konteynere gonderdi; ama yeni surumler NASM'siz yerelde derlenir (Stratum: aws-lc-sys
# 0.37.1, nasm yok, cmake var, yerel `cargo` 304 sn'de basarili; #175 sonrasi konteynerde bind-mount + CARGO_BUILD_JOBS=2
# ile 972 sn sinirinda bitmedi). Kaniti olan en dusuk surum taban alinir; altindaki/okunamayan surum konteynerde kalir.
AWS_LC_SYS_LOCAL_MIN = (0, 37, 0)


def _aws_lc_sys_builds_locally(lock_text: str) -> bool:
    """Cargo.lock'taki tum aws-lc-sys surumleri taban ya da ustu ve cmake kurulu (yerel NASM'siz derleme kanitli)."""
    if not shutil.which("cmake"):
        return False
    versions = re.findall(r'name = "aws-lc-sys"\s*\n\s*version = "(\d+)\.(\d+)\.(\d+)', lock_text)
    return bool(versions) and all(tuple(int(x) for x in v) >= AWS_LC_SYS_LOCAL_MIN for v in versions)


def _needs_system_libpq(lock_text: str) -> bool:
    """Fix #527 (duyet/glossary-rs, diesel postgres): pq-sys sistemdeki libpq'ya baglanir; Windows'ta PostgreSQL gelistirme
    dosyalari yoksa baglayici durur, resmi rust imajinda (buildpack-deps) hazirdir. `pq-src` libpq'yu kaynaktan derler."""
    if 'name = "pq-sys"' not in lock_text or 'name = "pq-src"' in lock_text:
        return False
    return not (shutil.which("pg_config") or os.environ.get("PQ_LIB_DIR"))


# Fix #817 (davefx/clipboardwire 22c0bd1): argumansiz `cargo run` masaustu istemcisini Windows'ta acti; program kullanicinin gercek
# panosunu okuyup yapilandirilan sunucuya gondermeye calisti, port hic acilmadi. Sunucu hali kokteki Dockerfile'da (`serve`).
INPUT_CRATES = ("arboard", "clipboard-win", "copypasta", "cli-clipboard", "rdev", "device_query", "enigo")
_FIX817_NOTE = ("Fix #817: uygulama panoyu ya da klavyeyi okuyan bir masaüstü istemcisi de içeriyor; kullanıcının oturumunda değil, "
                "depodaki Dockerfile'ın sunucusuyla kapsayıcıda çalıştırılıyor")


def reads_user_input(repo_dir: Path) -> bool:
    """Bagimlilik agaci panoya, klavyeye ya da fareye erisen bir crate iceriyor."""
    lock = repo_dir / "Cargo.lock"
    text = lock.read_text(encoding="utf-8", errors="ignore") if lock.is_file() else ""
    return any(f'name = "{c}"' in text for c in INPUT_CRATES)


def _needs_linux(repo_dir: Path, plan: dict) -> bool:
    """Native Windows build is doomed when the dependency tree has Unix-only native crates: use the container."""
    if os.name != "nt" or plan["framework"] != "rust":
        return False
    lock = repo_dir / "Cargo.lock"
    text = lock.read_text(encoding="utf-8", errors="ignore") if lock.exists() else ""
    if any(f'name = "{c.strip()}"' in text for c in UNIX_ONLY_CRATES):
        return True
    if not shutil.which("docker"):
        return False
    if _needs_system_libpq(text):  # Fix #527
        return True
    if _rust_needs_libclang(repo_dir) and not _host_has_libclang():  # Fix #935
        return True
    if 'name = "openssl-src"' not in text and _aws_lc_sys_builds_locally(text):  # Fix #335
        return False
    return any(f'name = "{c}"' in text for c in WINDOWS_TOOL_CRATES)


# Fix #128: depo .cargo/config.toml'u konteynerde bulunmayan bir baglayici/hedef isteyebilir.
_LINUX_GNU = "x86_64-unknown-linux-gnu"
# Fix #316: repo `[build] target` olarak x86_64 musl bildirmisse gnu'ya zorlanmaz (libc tipleri farkli: qarax-init
# `ioctl(fd, SIOCGIFFLAGS as c_int)` gnu'da u64 ister -> E0308); musl-tools + rustup target ile reponun hedefi derlenir.
_LINUX_MUSL = "x86_64-unknown-linux-musl"
RUST_MUSL_PRELUDE = ("(apt-get update && apt-get install -y --no-install-recommends musl-tools"
                     " || echo 'UYARI: musl-tools kurulamadi, derlemeye devam ediliyor')"
                     f"; (rustup target add {_LINUX_MUSL} || echo 'UYARI: musl hedefi eklenemedi, derlemeye devam ediliyor')")
RUST_MUSL_NOTE = f"Fix #316: .cargo/config.toml hedefi {_LINUX_MUSL}; konteynerde musl-tools + rustup target add ile o hedef derlenir"


def _rust_wants_musl(repo_dir: Path) -> bool:
    """`.cargo/config.toml` `[build] target` acikca x86_64 musl ise True; baska her durumda False."""
    for name in ("config.toml", "config"):
        f = repo_dir / ".cargo" / name
        if f.is_file():
            return ((_toml(f).get("build") or {}).get("target")) == _LINUX_MUSL
    return False


def _cargo_config_overrides(repo_dir: Path) -> tuple[tuple, list]:
    """Resmi rust:1 imajinda olmayan baglayici/hedef ayarlarini ortam degiskeniyle etkisizlestirir.

    rari-build/rari: [target.x86_64-unknown-linux-gnu] rustflags = ["-C", "link-arg=-fuse-ld=mold"] -> "cannot find
    'ld'". qarax/qarax: [build] target = "x86_64-unknown-linux-musl" -> "x86_64-linux-musl-gcc" yok. Cargo'da RUSTFLAGS
    target.<triple>.rustflags'in, CARGO_BUILD_TARGET de build.target'in onune gecer. Degerler bosluksuz sabitlerdir.
    """
    cfg = {}
    for name in ("config.toml", "config"):
        f = repo_dir / ".cargo" / name
        if f.is_file():
            cfg = _toml(f)
            break
    if not cfg:
        return (), []
    env: list[str] = []
    notes: list[str] = []
    gnu = ((cfg.get("target") or {}).get(_LINUX_GNU) or {})
    flags = gnu.get("rustflags") if isinstance(gnu.get("rustflags"), list) else []
    if any("fuse-ld=" in str(x) for x in flags):
        rest = [str(x) for x in flags if "fuse-ld=" not in str(x)]
        rest = [x for i, x in enumerate(rest) if not (x == "-C" and (i + 1 == len(rest) or rest[i + 1] == "-C"))]
        if not rest and not (cfg.get("build") or {}).get("rustflags"):
            env.append("RUSTFLAGS=-Copt-level=0")  # dev profilinin varsayilani; yalniz config'teki bayragi ezer
            notes.append("Fix #128: .cargo/config.toml özel bağlayıcı (-fuse-ld) istiyor; konteynerde varsayılan bağlayıcı kullanıldı")
    if isinstance(gnu.get("linker"), str):
        env.append(f"CARGO_TARGET_{_LINUX_GNU.upper().replace('-', '_')}_LINKER=cc")
        notes.append("Fix #128: .cargo/config.toml özel linker istiyor; konteynerde cc kullanıldı")
    target = (cfg.get("build") or {}).get("target")
    if isinstance(target, str) and target not in (_LINUX_GNU, _LINUX_MUSL):  # Fix #316: x86_64 musl zorlanmaz
        env.append(f"CARGO_BUILD_TARGET={_LINUX_GNU}")
        notes.append(f"Fix #128: .cargo/config.toml hedefi {target}; konteynerde {_LINUX_GNU} derlendi")
    return tuple(env), notes


# Fix #41: old vendored C (e.g. liberasurecode via autotools) fails on newer GCC warnings under -Werror.
C_BUILD_CRATES = ("cc", "cmake", "autotools", "bindgen")
C_NOERROR_ENV = ("CFLAGS=-Wno-error", "CXXFLAGS=-Wno-error")
C_NOERROR_NOTE = "C bağımlılığı: -Werror kapatıldı (CFLAGS=-Wno-error)"
_LOCK_NAME = re.compile(r'^name = "([^"]+)"', re.MULTILINE)
_CFLAGS_WORD = re.compile(r"\bC(?:XX)?FLAGS\b")


def _needs_c_noerror(repo_dir: Path) -> bool:
    """Cargo.lock has a crate that likely compiles C, and neither the env nor the repo already sets CFLAGS."""
    if os.environ.get("CFLAGS") is not None:
        return False
    for rel in (".cargo/config.toml", ".cargo/config", "Dockerfile", ".env"):
        p = repo_dir / rel
        try:
            if p.is_file() and _CFLAGS_WORD.search(p.read_text(encoding="utf-8", errors="ignore")):
                return False
        except OSError:
            pass
    lock = repo_dir / "Cargo.lock"
    try:
        text = lock.read_text(encoding="utf-8", errors="ignore") if lock.is_file() else ""
    except OSError:
        return False
    return any(n.endswith("-sys") or n in C_BUILD_CRATES for n in _LOCK_NAME.findall(text))


# Fix #192: bindgen/clang-sys libclang.so ister; resmi rust:1 imajinda yoktur ("Unable to find libclang", rari-build/rari
# ve qarax/qarax). Cargo.lock'ta bu crate'lerden biri varsa yalniz Docker yolunda derlemeden once libclang-dev kurulur;
# apt hatasi uyari yazar, derleme surer. Diger Rust projelerinin komutu degismez.
LIBCLANG_CRATES = ("bindgen", "clang-sys")
RUST_LIBCLANG_PRELUDE = ("(apt-get update && apt-get install -y --no-install-recommends libclang-dev"
                         " || echo 'UYARI: libclang-dev kurulamadi, derlemeye devam ediliyor')")
RUST_LIBCLANG_NOTE = "Fix #192: bindgen/clang-sys bağımlılığı; konteynerde libclang-dev kurulur"


def _host_has_libclang() -> bool:
    """Fix #935: ana makinede bindgen'in bulabilecegi libclang.dll/clang.dll var mi (LIBCLANG_PATH, PATH, standart LLVM konumu)."""
    names = ("libclang.dll", "clang.dll")
    dirs = []
    env_path = (os.environ.get("LIBCLANG_PATH") or "").strip().strip('"')
    if env_path:
        p = Path(env_path)
        if p.is_file() and p.name.lower() in names:
            return True
        dirs.append(p)
    dirs += [Path(d) for d in (os.environ.get("PATH") or "").split(getattr(os, "pathsep", ";")) if d]
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if base:
            dirs.append(Path(base) / "LLVM" / "bin")
    for d in dirs:
        try:
            if any((d / n).is_file() for n in names):
                return True
        except OSError:
            continue
    return False


def _rust_needs_libclang(repo_dir: Path) -> bool:
    lock = repo_dir / "Cargo.lock"
    try:
        text = lock.read_text(encoding="utf-8", errors="ignore") if lock.is_file() else ""
    except OSError:
        return False
    return any(n in LIBCLANG_CRATES for n in _LOCK_NAME.findall(text))


# Fix #301: prost-build (tonic-build / tonic-prost-build ona dayanir) `protoc` calistirir; resmi rust:1 imajinda yoktur
# ("Could not find `protoc`", qarax/qarax build script). Cargo.lock'ta prost-build var VE protoc'u kendisi getiren bir
# crate (protoc-bin-vendored, protobuf-src, protoc-prebuilt) yoksa Docker yolunda derlemeden once protobuf-compiler kurulur;
# apt hatasi uyari yazar, derleme surer. Diger Rust projelerinin komutu degismez.
PROTOC_CRATES = ("prost-build",)
PROTOC_BUNDLED_CRATES = ("protoc-bin-vendored", "protobuf-src", "protoc-prebuilt")
RUST_PROTOC_PRELUDE = ("(apt-get update && apt-get install -y --no-install-recommends protobuf-compiler libprotobuf-dev"
                       " || echo 'UYARI: protobuf-compiler kurulamadi, derlemeye devam ediliyor')")
RUST_PROTOC_NOTE = "Fix #301: prost-build bağımlılığı (protoc gerekir); konteynerde protobuf-compiler kurulur"


def _rust_needs_protoc(repo_dir: Path) -> bool:
    lock = repo_dir / "Cargo.lock"
    try:
        text = lock.read_text(encoding="utf-8", errors="ignore") if lock.is_file() else ""
    except OSError:
        return False
    names = set(_LOCK_NAME.findall(text))
    return any(n in names for n in PROTOC_CRATES) and not any(n in names for n in PROTOC_BUNDLED_CRATES)


_GO_MAIN_PKG = re.compile(r"^package\s+main\b", re.MULTILINE)
_GO_NON_APP_DIRS = {"example", "examples", "_examples", "test", "tests", "testdata", "docs", "doc", "benchmark",
                    "benchmarks", "tools", "hack", "scripts", "setup", "install", "installer", "gen", "generate",
                    "codegen", "mock", "mocks"}  # setup/: goravel/gin paket kurulum yardimcisi (package main)
_GO_MAX_FILES = 3000


def _rust_virtual_workspace_library_reason(repo_dir: Path, root: dict) -> Optional[str]:
    """Fix #198: kok [package] yok (sanal workspace) ve hicbir uyede binary hedefi yoksa `cargo run` "a bin target must
    be available" ile duser (actix/actix-extras, Authkestra/authkestra). En az bir uye kutuphane hedefi (src/lib.rs
    ya da [lib]) gostermeli; uye cozulemezse ya da herhangi bir uyede binary varsa karar verilmez."""
    ws = root.get("workspace") if root else None
    if not isinstance(ws, dict):
        return None
    seen = libs = 0
    for pattern in ws.get("members") or []:
        if not isinstance(pattern, str):
            return None
        try:
            dirs = sorted(repo_dir.glob(pattern))
        except (ValueError, NotImplementedError):
            return None
        for d in dirs:
            if not (d / "Cargo.toml").is_file():
                continue
            m = _toml(d / "Cargo.toml")
            if not m:
                return None
            try:
                if _crate_bins(d, m):
                    return None
            except (OSError, TypeError, AttributeError):
                return None
            seen += 1
            libs += isinstance(m.get("lib"), dict) or (d / "src" / "lib.rs").is_file()
    if not seen or not libs:
        return None
    return f"Fix #198: Rust kütüphane çalışma alanı ({seen} üye, hiçbirinde binary hedefi yok)"


def _rust_library_reason(repo_dir: Path) -> Optional[str]:
    """Fix #125: kok [package] binary uretmiyor (yalniz src/lib.rs) ve hicbir uye binary'si web catisina bagli
    degilse repo bir Rust kutuphanesidir (Arthurdw/rovo: axum eklentisi; tek binary rovo-lsp editor sunucusu).
    """
    root = _toml(repo_dir / "Cargo.toml")
    pkg = root.get("package") if root else None
    if not pkg:
        return _rust_virtual_workspace_library_reason(repo_dir, root)
    has_lib = isinstance(root.get("lib"), dict) or (repo_dir / "src" / "lib.rs").is_file()
    if not has_lib:  # olumlu kanit: kutuphane hedefi gorulmeden karar verilmez
        return None
    try:
        if _crate_bins(repo_dir, root):
            return None
    except (OSError, TypeError, AttributeError):
        return None
    for pattern in (root.get("workspace") or {}).get("members") or []:
        if not isinstance(pattern, str):
            continue
        try:
            dirs = sorted(repo_dir.glob(pattern))
        except (ValueError, NotImplementedError):
            continue
        for d in dirs:
            m = _toml(d / "Cargo.toml") if (d / "Cargo.toml").is_file() else None
            if not m:
                continue
            deps = " ".join((m.get("dependencies") or {}).keys())
            web = any(re.search(rf"(^|\s){re.escape(w)}(\s|$)", deps) for w in RUST_WEB_DEPS)
            try:
                if web and _crate_bins(d, m):
                    return None
            except (OSError, TypeError, AttributeError):
                continue
    name = pkg.get("name") or repo_dir.name
    return f"Fix #125: Rust kütüphanesi ({name}: kök paket binary üretmiyor, web sunucusu binary'si yok)"


class _GoScan(NamedTuple):
    pkgs: dict  # goreli klasor ("." = kok) -> (uygulama klasoru mu, [`package main` dosya adlari]); yalniz main'li klasorler
    seen_go: bool  # ornek/test klasorleri disinda _test olmayan bir .go dosyasi goruldu mu
    truncated: bool  # _GO_MAX_FILES siniri asildi, tarama eksik


_GO_BUILD_IGNORE = re.compile(r"^\s*//\s*(?:go:build|\+build)\s+ignore\s*$", re.M)


def _go_main_file(path: Path, strict: bool) -> Optional[bool]:
    """Dosya `package main` mi? Okunamazsa None. strict: `//go:build ignore` / `// +build ignore` main kaniti degildir."""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            head = fh.read(4000)
    except OSError:
        return None
    m = _GO_MAIN_PKG.search(head)
    if not m:
        # paket bildirimi hic okunamayan `main.go` (kirpik/sablon dosya) eski davranisla main sayilir
        if path.name == "main.go" and not re.search(r"^package\s+\w+", head, re.M):
            return not (strict and _GO_BUILD_IGNORE.search(head))
        return False
    return not (strict and _GO_BUILD_IGNORE.search(head[:m.start()]))


def _go_scan_packages(repo_dir: Path) -> _GoScan:
    """Fix #154: hedef secimi (`_go_main_target`) ile kutuphane karari (`_go_library_reason`) ayni aday taramasini kullanir.

    go.mod varken (strict): `_`/`.` ile baslayan klasorler (`_example`...), `vendor`/`testdata` ve kendi go.mod'u olan
    alt modul klasorleri taranmaz; `_test.go` ve ignore etiketli dosyalar main kaniti degildir. go.mod yoksa (dep/glide)
    yalniz Fix #118 kurallari gecerlidir."""
    strict = (repo_dir / "go.mod").is_file()
    skip = {s.lower() for s in REPO_SKIP_DIRS}
    pkgs: dict = {}
    seen_go = False
    count = 0
    truncated = False
    for root, dirs, files in os.walk(repo_dir, topdown=True, followlinks=False, onerror=lambda _e: None):
        root_path = Path(root)
        keep = []
        for d in sorted(dirs):
            low = d.lower()
            if low in skip or (d.startswith(".") and low != ".github"):
                continue
            if strict and (d.startswith("_") or low in ("vendor", "testdata") or (root_path / d / "go.mod").is_file()):
                continue
            keep.append(d)
        dirs[:] = keep
        rel = root_path.relative_to(repo_dir).as_posix()
        rel_parts = [] if rel == "." else rel.split("/")
        app = not any(p.lower() in _GO_NON_APP_DIRS for p in rel_parts)
        mains: list = []
        for fname in sorted(files):
            if not fname.lower().endswith(".go"):
                continue
            count += 1
            if count > _GO_MAX_FILES:
                truncated = True
                break
            if fname.endswith("_test.go"):
                continue
            is_main = _go_main_file(root_path / fname, strict)
            if app and is_main is not None:
                seen_go = True
            if is_main:
                mains.append(fname)
        if mains:
            pkgs[rel] = (app, mains)
        if truncated:
            break
    return _GoScan(pkgs, seen_go, truncated)


def _go_app_scan(repo_dir: Path) -> tuple:
    """(uygulama .go dosyasi goruldu mu, ornek/test disinda `package main` var mi). Ornek/test klasorleri ve _test.go sayilmaz.

    Fix #118 taramasi; Fix #151 Hugo karari da kullanir. Fix #154: `_go_scan_packages` ile ortak aday taramasi."""
    scan = _go_scan_packages(repo_dir)
    return scan.seen_go, any(app for app, _files in scan.pkgs.values())


def _go_library_reason(repo_dir: Path) -> Optional[str]:
    """Fix #118: ornek/test/dokuman klasorleri disinda hic `package main` yoksa repo bir Go kutuphanesi/SDK'sidir.

    'go run .' boyle repolarda 'is not a main package' ya da 'no Go files' verir; calistirilacak sunucu yoktur.
    """
    seen_go, has_main = _go_app_scan(repo_dir)
    if has_main or not seen_go:
        return None
    return "Fix #118: örnek/test klasörleri dışında `package main` yok → Go kütüphanesi/SDK (çalıştırılacak sunucu yok)"


_GRADLE_SERVES_RE = re.compile(
    r"""(?:id\s*\(?\s*['"](?:application|war)['"]|apply\s+plugin\s*:\s*['"](?:application|war)['"]"""
    r"""|\bapplication\s*\{|org\.springframework\.boot|spring-boot-starter-web|io\.quarkus|io\.micronaut\.application"""
    r"""|org\.gretty|bmuschko\.tomcat|io\.ktor|ktor-server|springBoot|spring-boot)""", re.I)


def _gradle_library_reason(repo_dir: Path) -> Optional[str]:
    """Fix #242: Gradle'da application/war/Spring Boot/Quarkus/Micronaut/Ktor eklentisi hicbir build dosyasinda (kok, alt
    projeler, gradle/*.toml) yoksa `./gradlew run` calistirilacak bir sunucu yoktur: kutuphane (joke/spring-factory:
    java-library + java-platform alt projeleri). Android Fix'i once `_plan`'da elenir."""
    files = [p for p in (repo_dir / "build.gradle", repo_dir / "build.gradle.kts") if p.is_file()]
    if not files:
        return None
    for pat in ("*/build.gradle", "*/build.gradle.kts", "*/*/build.gradle", "*/*/build.gradle.kts",
                "gradle/*.toml", "buildSrc/**/*.gradle", "buildSrc/**/*.kts"):
        files.extend(sorted(repo_dir.glob(pat))[:40])
    for f in files[:120]:
        if any(part in REPO_SKIP_DIRS for part in f.relative_to(repo_dir).parts):
            continue
        try:
            if _GRADLE_SERVES_RE.search(read_text_any(f)[:200_000]):
                return gradle_library.test_projects_only_reason(repo_dir)  # Fix #423
        except OSError:
            return None
    return ("library: Gradle'da application/war/Spring Boot/Quarkus/Micronaut/Ktor eklentisi yok (kök ve alt projeler); "
            "`gradlew run` çalıştırılacak sunucu yok — Fix #242")


_PHP_APP_ENTRIES = ("artisan", "public/index.php", "index.php", "public_html/index.php", "web/index.php", "bin/console")


def _php_library_reason(repo_dir: Path) -> Optional[str]:
    """Fix #257: composer.json'da `type` yok (varsayilan `library`) ve uygulama girisi de yok (artisan, public/index.php,
    kok index.php, web/index.php, bin/console) -> Composer paketi/eklentisi: `php -S` ile servis edilecek bir sey yoktur
    (jeffersongoncalves/filament-matomo: Filament eklentisi, tests/ + src/ + resources/). `type: project` ya da bir giris
    dosyasi varsa karar degismez. Fix #548: acikca paket turu yazan depo da pakettir; `composer serve` ile acilan
    gelistirme uygulamasi (testbench) varsa ise uygulama gibi calisir."""
    f = repo_dir / "composer.json"
    if not f.is_file():
        return None
    try:
        data = json.loads(read_text_any(f))
    except ValueError:
        return None
    if not isinstance(data, dict) or any((repo_dir / e).is_file() for e in _PHP_APP_ENTRIES):
        return None
    if php_package.workbench_run(repo_dir, 0):
        return None
    if "type" in data:
        return (f"library: Composer paketi (composer.json type: {data['type']}, açılacak sayfa yok) — Fix #548"
                if php_package.is_declared_package(repo_dir) else None)
    return "library: Composer paketi (composer.json'da type yok, artisan/public/index.php/index.php giriş noktası yok) — Fix #257"


def analyze_polyglot(repo_dir: Path, port: int, found_markers: list, env_vars: list,
                     force_container: bool = False) -> Optional[StackInfo]:
    """`force_container` (Fix #342): skip the local-toolchain branch; same plan, official Linux image."""
    plan = _plan(repo_dir, port)
    has_dockerfile = (repo_dir / "Dockerfile").exists()
    prebuilt = has_dockerfile and dockerfile_needs_prebuilt(repo_dir)
    if prebuilt:
        found_markers = list(found_markers) + ["Dockerfile önceden derlenmiş çıktı (bin/ vb.) bekliyor → Dockerfile yolu atlandı"]
    if plan and plan.get("library_reason"):  # Fix #151: Hugo temasi, calistirilacak site/exampleSite yok
        if not has_dockerfile:
            return StackInfo(
                framework="library", is_standard=True, install_command=None, run_command=None,
                has_dockerfile=False, detected_files=list(found_markers) + [plan["library_reason"]],
                services=[], env_vars=env_vars,
            )
        plan = None  # Dockerfile varsa komut uydurulmaz; asagida Dockerfile yoluna (ya da None'a) duser
    if plan is None and (not has_dockerfile or prebuilt):
        return None

    # Fix #240: EXPOSE'suz, sunucu komutsuz Dockerfile (yalniz test/derleme asamalari) kutuphane kararini engellemez
    if plan and plan["framework"] in ("go", "rust", "ruby_rack", "ruby_rails", "java_gradle", "java_maven", "php") and not dockerfile_serves(repo_dir):
        lib_reason = {"go": _go_library_reason, "rust": _rust_library_reason,
                      "ruby_rack": _ruby_gem_library_reason, "ruby_rails": _ruby_gem_library_reason,
                      "java_gradle": _gradle_library_reason, "java_maven": maven_modules.library_reason, "php": _php_library_reason}[plan["framework"]](repo_dir)
        if lib_reason:
            return StackInfo(
                framework="library", is_standard=True, install_command=None, run_command=None,
                has_dockerfile=has_dockerfile, detected_files=list(found_markers) + [lib_reason],
                services=[], env_vars=env_vars,
            )

    if plan and plan["framework"] in ("go", "rust"):
        cli_reason = _go_cli_reason(repo_dir) if plan["framework"] == "go" else _rust_cli_reason(repo_dir)
        if cli_reason:
            return StackInfo(
                framework="cli", is_standard=True, install_command=None, run_command=None,
                has_dockerfile=has_dockerfile, detected_files=list(found_markers) + [cli_reason],
                services=[], env_vars=env_vars,
            )

    if plan and plan["framework"] == "rust" and reads_user_input(repo_dir):  # Fix #817
        if stack := dockerfile_stack(repo_dir, port, list(found_markers), _FIX817_NOTE):
            return stack

    # Fix #151: docker_only plan (--themesDir /tmp/themes + sembolik bag yalniz konteynerde var) yerel hugo'ya verilmez
    if (plan and not force_container and not plan.get("docker_only") and shutil.which(plan["tool"])
            and not _needs_linux(repo_dir, plan)
            # Fix #167: kurulu hugo bildirilen surumu karsilamiyorsa (ve docker varsa) konteyner yolu
            and not (plan["tool"] == "hugo" and shutil.which("docker") and _hugo_local_mismatch(repo_dir))):
        framework, install = plan["framework"], plan["install"]
        run = f"PORT={port} {plan['run']}"  # runner strips the prefix into the child env
    elif plan and shutil.which("docker"):
        framework = plan["framework"] + "_docker"
        install = None  # install runs inside the container, before the app
        extra_env = tuple(plan.get("extra_env") or ())  # Fix #425
        if plan["framework"] == "rust" and _needs_c_noerror(repo_dir):
            extra_env = C_NOERROR_ENV
            found_markers = list(found_markers) + [C_NOERROR_NOTE]
        if plan["framework"] == "rust":
            cargo_env, cargo_notes = _cargo_config_overrides(repo_dir)
            extra_env = tuple(extra_env) + cargo_env + RUST_LEAN_ENV
            extra_env = extra_env + _rust_low_mem_env(repo_dir)  # Fix #186
            found_markers = list(found_markers) + cargo_notes
        if plan["framework"] == "php" and "artisan serve" in (plan.get("run") or ""):  # Fix #274
            log_env = laravel_log_env(repo_dir)
            if log_env:
                extra_env = tuple(extra_env) + log_env
                found_markers = list(found_markers) + [
                    "Fix #274: Laravel konteynerinde LOG_CHANNEL=stderr verildi; HTTP 500 yığın izi konteyner günlüğüne düşer"]
            cache_env = laravel_cache_env(repo_dir)  # Fix #285
            if cache_env:
                extra_env = tuple(extra_env) + cache_env
                found_markers = list(found_markers) + [
                    "Fix #285: CACHE_STORE=database ama `cache` tablosunu kuran migration yok; migrate ve sunucu CACHE_STORE=array ile çalışır"]
        if plan["framework"] in ("ruby_rails", "ruby_rack"):  # Fix #294
            from backend.services.local_host_env import local_host_env
            host_env = local_host_env(repo_dir)
            if host_env:
                extra_env = tuple(extra_env) + host_env
                found_markers = list(found_markers) + [
                    "Fix #294: kaynak ENV.fetch ile gizli olmayan host anahtarı istiyor ve tanımsız; " + ", ".join(host_env) + " verildi"]
        docker_pre = plan.get("docker_pre") or ""
        if plan["framework"] == "rust" and _rust_needs_libclang(repo_dir):  # Fix #192
            docker_pre = f"{docker_pre}; {RUST_LIBCLANG_PRELUDE}" if docker_pre else RUST_LIBCLANG_PRELUDE
            found_markers = list(found_markers) + [RUST_LIBCLANG_NOTE]
        if plan["framework"] == "rust":  # Fix #536
            gtk_pre, gtk_note = rust_system_libs.prelude(repo_dir)
            if gtk_pre:
                docker_pre = f"{docker_pre}; {gtk_pre}" if docker_pre else gtk_pre
                found_markers = list(found_markers) + [gtk_note]
        if plan["framework"] == "rust" and _rust_wants_musl(repo_dir):  # Fix #316
            docker_pre = f"{docker_pre}; {RUST_MUSL_PRELUDE}" if docker_pre else RUST_MUSL_PRELUDE
            found_markers = list(found_markers) + [RUST_MUSL_NOTE]
        if plan["framework"] == "rust" and _rust_needs_protoc(repo_dir):  # Fix #301
            docker_pre = f"{docker_pre}; {RUST_PROTOC_PRELUDE}" if docker_pre else RUST_PROTOC_PRELUDE
            found_markers = list(found_markers) + [RUST_PROTOC_NOTE]
        bind_env = _rust_bind_env(repo_dir) if plan["framework"] == "rust" else None  # Fix #232
        if bind_env:
            extra_env = tuple(extra_env) + (f"{bind_env}=0.0.0.0",)
            found_markers = list(found_markers) + [
                f"Fix #232: kaynakta {bind_env} varsayılanı 127.0.0.1; konteynerde 0.0.0.0 verildi, ana makine portu yalnız 127.0.0.1'e yayımlanır"]
        if plan["framework"] == "rust":  # Fix #196: eksik rust-embed klasoru (arayuz derleme ciktisi)
            from backend.services import rust_embed
            embed_pre = rust_embed.embed_prelude(repo_dir)
            if embed_pre:
                docker_pre = f"{docker_pre}; {embed_pre}" if docker_pre else embed_pre
                found_markers = list(found_markers) + [rust_embed.NOTE]
                fe_pre = rust_embed.frontend_build_prelude(repo_dir)  # Fix #263
                if fe_pre:
                    docker_pre = f"{docker_pre}; {fe_pre}"
                    found_markers = list(found_markers) + [rust_embed.FRONTEND_NOTE]
                else:
                    from backend.services import rust_wasm_ui
                    wasm_pre, wasm_note = rust_wasm_ui.prelude(repo_dir, rust_embed.missing_embed_dirs(repo_dir))  # Fix #561
                    if wasm_pre:
                        docker_pre = f"{docker_pre}; {wasm_pre}"
                        found_markers = list(found_markers) + [wasm_note]
        sibling_pre, sibling_note = sibling_build.sibling_prelude(repo_dir)  # Fix #427
        if sibling_pre:
            docker_pre = f"{docker_pre}; {sibling_pre}" if docker_pre else sibling_pre
            found_markers = list(found_markers) + [sibling_note]
        if plan["framework"] == "java_gradle":  # Fix #830
            from backend.services import container_memory, gradle_memory
            if calm := gradle_memory.prelude(repo_dir, container_memory.engine_memory()):
                docker_pre = f"{calm}; {docker_pre}" if docker_pre else calm
                found_markers = list(found_markers) + [gradle_memory.NOTE]
        if plan["framework"] == "java_maven":  # Fix #914
            from backend.services import maven_build
            docker_pre = f"{maven_build.OPTS_PRELUDE}; {docker_pre}" if docker_pre else maven_build.OPTS_PRELUDE
        if plan["framework"] in ("java_gradle", "java_maven"):  # Fix #841
            from backend.services import java_preview
            if preview := java_preview.prelude(repo_dir):
                docker_pre = f"{preview}; {docker_pre}" if docker_pre else preview
                found_markers = list(found_markers) + [java_preview.NOTE]
        docker_run = plan.get("docker_run") or plan["run"]
        if plan["framework"] == "php" and "artisan serve" in docker_run:  # Fix #296
            from backend.services import laravel_assets
            with_assets = laravel_assets.with_build(repo_dir, docker_run, port)  # Fix #771
            if with_assets != docker_run:
                docker_run = with_assets
                found_markers = list(found_markers) + [laravel_assets.NOTE]
            docker_run = laravel_serve_keep_env(docker_run)
        # Fix #353: `cargo build && cargo run` compiled every crate twice on the bind mount (fluidbox: `Finished in 6m 59s`, then
        # 246 crates again until the 973 s cap; rim-server 7m14s + 5m45s). `cargo run` builds what it runs, so Rust containers
        # run it alone (the -p/--bin selection of #314 stays in the run command).
        docker_install = None if plan["framework"] == "rust" else plan["install"]
        from backend.services import build_volumes
        outputs = {"rust": build_volumes.cargo_target, "java_maven": build_volumes.maven, "java_gradle": build_volumes.gradle}
        cache = outputs[plan["framework"]](repo_dir) if plan["framework"] in outputs else ()  # Fix #762, #763
        if plan["framework"] in ("ruby_rails", "ruby_rack"):
            cache = build_volumes.ruby_gems(repo_dir, plan["image"])  # Fix #912
        run = _containerize(repo_dir, port, plan["image"], docker_install, docker_run, extra_env,
                            app_port=plan.get("health_port"), pre=docker_pre,
                            volumes=(*(plan.get("volumes") or ()), *cache),  # Fix #150
                            loopback_publish=bool(bind_env))
        if plan.get("health_note"):  # Fix #66: container port from README curl example, health check on host port
            found_markers = list(found_markers) + [plan["health_note"]]
    elif has_dockerfile and not prebuilt and shutil.which("docker"):
        framework = "dockerfile"
        install, run = _dockerfile_cmds(repo_dir, port)
    else:
        return None

    if plan and plan.get("note"):
        found_markers = list(found_markers) + [plan["note"]]
    if plan and plan.get("readme_note"):  # Fix #42
        found_markers = list(found_markers) + [plan["readme_note"]]
    service = {
        "id": "backend", "role": "backend", "name": f"Service ({framework})", "framework": framework,
        "working_dir": ".", "install_command": install, "run_command": run, "port": port, "enabled": True,
    }
    return StackInfo(
        framework=framework, is_standard=True, install_command=install, run_command=run,
        has_dockerfile=has_dockerfile, detected_files=found_markers, services=[service], env_vars=env_vars,
    )
